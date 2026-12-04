"""Persist approval-only proposals and audit events."""
import sqlalchemy as sa
from alembic import op

revision = "0014_decisions"
down_revision = "0013_monitoring"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "decisions", sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("identity", sa.String(64), nullable=False), sa.Column("revision", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer, sa.ForeignKey("dataset_versions.version"), nullable=False),
        sa.Column("product", sa.Text, nullable=False), sa.Column("store", sa.Text),
        sa.Column("kind", sa.String(20), nullable=False), sa.Column("status", sa.String(12), nullable=False),
        sa.Column("evidence", sa.JSON, nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("identity", "revision", name="uq_decision_evidence"),
    )
    op.create_index("ix_decision_status", "decisions", ["status", "created_at"])
    op.create_table(
        "decision_events", sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("decision_id", sa.String(36), sa.ForeignKey("decisions.id"), nullable=False),
        sa.Column("status", sa.String(12), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.Text, nullable=False), sa.Column("request_key", sa.String(36), unique=True),
        sa.Column("request_hash", sa.String(64)), sa.Column("response", sa.JSON),
    )
    op.create_index("ix_decision_events_history", "decision_events", ["decision_id", "id"])


def downgrade():
    op.drop_table("decision_events")
    op.drop_table("decisions")
