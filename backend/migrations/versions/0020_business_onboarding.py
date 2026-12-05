"""Persist operator-approved workspaces, profile settings and identity-bound invitations."""
import os

import sqlalchemy as sa
from alembic import op

revision = "0020_business_onboarding"
down_revision = "0019_workspace_rbac"
branch_labels = None
depends_on = None

INVITE_FUNCTIONS = (
    """CREATE FUNCTION public.stockwise_create_invite(
        p_tenant text, p_issuer text, p_actor text, p_revision integer, p_subject text,
        p_role text, p_hash text, p_expires timestamptz
    ) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
        PERFORM 1 FROM public.tenants WHERE id = p_tenant AND enabled FOR UPDATE;
        IF NOT FOUND OR p_role NOT IN ('manager','analyst','viewer') OR NOT EXISTS (
            SELECT 1 FROM public.tenant_memberships WHERE tenant_id = p_tenant AND issuer = p_issuer
             AND subject = p_actor AND enabled AND role = 'owner' AND revision = p_revision
        ) OR EXISTS (SELECT 1 FROM public.tenant_memberships WHERE tenant_id = p_tenant
                       AND issuer = p_issuer AND subject = p_subject) THEN RETURN false; END IF;
        INSERT INTO public.tenant_invitations (digest,tenant_id,issuer,subject,role,created_by,expires_at)
            VALUES (p_hash,p_tenant,p_issuer,p_subject,p_role,p_actor,p_expires);
        RETURN true;
    END $$""",
    """CREATE FUNCTION public.stockwise_accept_invite(
        p_tenant text, p_issuer text, p_subject text, p_hash text
    ) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    DECLARE accepted_role text;
    BEGIN
        PERFORM 1 FROM public.tenants WHERE id = p_tenant AND enabled FOR UPDATE;
        IF NOT FOUND OR EXISTS (SELECT 1 FROM public.tenant_memberships WHERE tenant_id = p_tenant
          AND issuer = p_issuer AND subject = p_subject) THEN RETURN false; END IF;
        UPDATE public.tenant_invitations SET consumed_at = clock_timestamp() WHERE digest = p_hash
         AND tenant_id = p_tenant AND issuer = p_issuer AND subject = p_subject
         AND consumed_at IS NULL AND expires_at > clock_timestamp()
         AND EXISTS (SELECT 1 FROM public.tenant_memberships WHERE tenant_id=p_tenant AND issuer=p_issuer
                      AND subject=tenant_invitations.created_by AND role='owner' AND enabled)
         RETURNING role INTO accepted_role;
        IF NOT FOUND THEN RETURN false; END IF;
        INSERT INTO public.tenant_memberships (tenant_id,issuer,subject,role,enabled,revision)
            VALUES (p_tenant,p_issuer,p_subject,accepted_role,true,1);
        RETURN true;
    END $$""",
)


def upgrade():
    connection = op.get_bind()
    postgres = connection.dialect.name == "postgresql"
    if not postgres:
        op.execute("DROP TRIGGER stockwise_membership_revision")
    with op.batch_alter_table("tenant_memberships", naming_convention={"pk": "%(table_name)s_pkey"}) as batch:
        batch.drop_constraint("tenant_memberships_pkey", type_="primary")
        batch.create_primary_key("tenant_memberships_pkey", ["issuer", "subject", "tenant_id"])
        if not postgres:
            batch.create_check_constraint("ck_tenant_membership_role", "role IN ('owner','manager','analyst','viewer')")
    if not postgres:
        op.execute("""CREATE TRIGGER stockwise_membership_revision AFTER UPDATE OF role, enabled, tenant_id
            ON tenant_memberships
            WHEN NEW.revision <= OLD.revision AND
                (NEW.role <> OLD.role OR NEW.enabled <> OLD.enabled OR NEW.tenant_id <> OLD.tenant_id)
            BEGIN UPDATE tenant_memberships SET revision = OLD.revision + 1
                WHERE issuer = NEW.issuer AND subject = NEW.subject AND tenant_id = NEW.tenant_id; END""")
    op.create_table(
        "tenant_businesses",
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("industry", sa.String(100)),
        sa.Column("currency", sa.String(3)),
        sa.Column("timezone", sa.String(80)),
        sa.Column("locale", sa.String(35)),
        sa.Column("region", sa.String(2)),
        sa.Column("owner_issuer", sa.String(255)),
        sa.Column("owner_subject", sa.String(255)),
        sa.Column("database_claim", sa.String(64), unique=True),
        sa.Column("artifact_claim", sa.String(64), unique=True),
        sa.Column("status", sa.String(12), sa.CheckConstraint("status IN ('approved','ready')"), nullable=False),
    )
    op.execute("""INSERT INTO tenant_businesses (tenant_id,name,status)
        SELECT tenant_id, 'Retail workspace', 'ready' FROM workspace_identity WHERE singleton = 1""")
    op.create_table(
        "tenant_invitations",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("issuer", sa.String(255), nullable=False),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("role", sa.String(8), sa.CheckConstraint("role IN ('manager','analyst','viewer')"), nullable=False),
        sa.Column("created_by", sa.String(255), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
    )
    if postgres:
        for statement in INVITE_FUNCTIONS:
            op.execute(statement)
        signatures = (
            "public.stockwise_create_invite(text,text,text,integer,text,text,text,timestamptz)",
            "public.stockwise_accept_invite(text,text,text,text)",
        )
        runtime = op.get_context().config.attributes.get("runtime_role", os.getenv("STOCKWISE_DB_RUNTIME_ROLE"))
        for signature in signatures:
            op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
            if runtime:
                role = connection.dialect.identifier_preparer.quote_identifier(runtime)
                op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {role}")
        if runtime:
            op.execute(f"GRANT SELECT ON tenant_businesses, tenant_invitations TO {role}")


def downgrade():
    raise RuntimeError("Restore a verified pre-migration backup to roll back business onboarding.")
