"""Add opaque application sessions without rewriting workspace data."""
from alembic import op
import sqlalchemy as sa

revision = "0017_application_sessions"
down_revision = "0016_decision_outcomes"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "application_sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("assertion_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("assertion_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_application_sessions_expires", "application_sessions", ["expires_at"])


def downgrade():
    op.drop_table("application_sessions")
