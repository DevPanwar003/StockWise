"""Add explicit membership roles, session revisions and append-only request audit."""
import os

import sqlalchemy as sa
from alembic import op

revision = "0019_workspace_rbac"
down_revision = "0018_tenant_isolation"
branch_labels = None
depends_on = None

ROLES = "role IN ('owner', 'manager', 'analyst', 'viewer')"

UPDATE_MEMBER = """
CREATE FUNCTION public.stockwise_update_member(
    actor_issuer text, actor_subject text, actor_revision integer, workspace text, target_subject text,
    proposed_role text, proposed_enabled boolean
) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE previous public.tenant_memberships%ROWTYPE;
BEGIN
    PERFORM 1 FROM public.tenants WHERE id = workspace AND enabled FOR UPDATE;
    IF NOT FOUND OR NOT EXISTS (
        SELECT 1 FROM public.tenant_memberships WHERE issuer = actor_issuer AND subject = actor_subject
        AND tenant_id = workspace AND enabled AND role = 'owner' AND revision = actor_revision
    ) THEN RETURN 'forbidden'; END IF;
    IF proposed_role NOT IN ('owner','manager','analyst','viewer') OR proposed_enabled IS NULL THEN
        RETURN 'forbidden';
    END IF;
    SELECT * INTO previous FROM public.tenant_memberships WHERE issuer = actor_issuer
        AND subject = target_subject AND tenant_id = workspace;
    IF NOT FOUND THEN RETURN 'missing'; END IF;
    IF previous.role = 'owner' AND previous.enabled AND (proposed_role <> 'owner' OR NOT proposed_enabled)
        AND (SELECT count(*) FROM public.tenant_memberships WHERE tenant_id = workspace AND enabled AND role = 'owner') <= 1
    THEN RETURN 'last_owner'; END IF;
    IF previous.role <> proposed_role OR previous.enabled <> proposed_enabled THEN
        UPDATE public.tenant_memberships SET role = proposed_role, enabled = proposed_enabled, revision = revision + 1
         WHERE issuer = actor_issuer AND subject = target_subject AND tenant_id = workspace;
    END IF;
    RETURN 'updated';
END $$;
"""


def upgrade():
    op.add_column("tenant_memberships", sa.Column("role", sa.String(8), sa.CheckConstraint(ROLES),
                                                nullable=False, server_default="manager"))
    op.add_column("tenant_memberships", sa.Column("revision", sa.Integer, nullable=False, server_default="1"))
    op.add_column("application_sessions", sa.Column("membership_revision", sa.Integer, nullable=False, server_default="0"))
    op.create_table(
        "workspace_access_audit",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("workspace_identity.tenant_id"), nullable=False),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.Column("issuer", sa.String(255), nullable=False),
        sa.Column("action", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("request_id", sa.String(32), nullable=False),
    )
    op.create_index("ix_workspace_access_audit_at", "workspace_access_audit", ["created_at", "id"])
    connection = op.get_bind()
    if connection.dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION public.stockwise_membership_revision() RETURNS trigger
            LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
            BEGIN
                IF (NEW.role, NEW.enabled, NEW.tenant_id) IS DISTINCT FROM (OLD.role, OLD.enabled, OLD.tenant_id)
                THEN NEW.revision := OLD.revision + 1; END IF;
                RETURN NEW;
            END $$""")
        op.execute("""CREATE TRIGGER stockwise_membership_revision
            BEFORE UPDATE OF role, enabled, tenant_id ON tenant_memberships
            FOR EACH ROW EXECUTE FUNCTION public.stockwise_membership_revision()""")
        op.execute("ALTER TABLE workspace_access_audit ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE workspace_access_audit FORCE ROW LEVEL SECURITY")
        op.execute("""CREATE POLICY stockwise_workspace ON workspace_access_audit
            USING (tenant_id = (SELECT tenant_id FROM workspace_identity WHERE singleton = 1))
            WITH CHECK (tenant_id = (SELECT tenant_id FROM workspace_identity WHERE singleton = 1))""")
        op.execute(UPDATE_MEMBER)
        signature = "public.stockwise_update_member(text, text, integer, text, text, text, boolean)"
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        runtime = op.get_context().config.attributes.get("runtime_role", os.getenv("STOCKWISE_DB_RUNTIME_ROLE"))
        if runtime:
            role = connection.dialect.identifier_preparer.quote_identifier(runtime)
            op.execute(f"GRANT SELECT, INSERT ON workspace_access_audit TO {role}")
            op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {role}")
    else:
        op.execute("""CREATE TRIGGER stockwise_membership_revision AFTER UPDATE OF role, enabled, tenant_id
            ON tenant_memberships
            WHEN NEW.revision <= OLD.revision AND
                (NEW.role <> OLD.role OR NEW.enabled <> OLD.enabled OR NEW.tenant_id <> OLD.tenant_id)
            BEGIN
                UPDATE tenant_memberships SET revision = OLD.revision + 1
                  WHERE issuer = NEW.issuer AND subject = NEW.subject;
            END""")
        for action in ("UPDATE", "DELETE"):
            op.execute(f"""CREATE TRIGGER no_audit_{action.lower()} BEFORE {action} ON workspace_access_audit
                            BEGIN SELECT RAISE(ABORT, 'Access audit is append-only'); END""")


def downgrade():
    raise RuntimeError("Restore a verified pre-migration backup to roll back workspace access controls.")
