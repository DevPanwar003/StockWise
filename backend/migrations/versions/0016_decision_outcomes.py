"""Link approved decisions to explicit immutable execution evidence."""
from alembic import op
import sqlalchemy as sa

revision = "0016_decision_outcomes"
down_revision = "0015_business_reports"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "decision_outcome_links",
        sa.Column("decision_id", sa.String(36), sa.ForeignKey("decisions.id"), primary_key=True),
        sa.Column("order_line_id", sa.String(36), sa.ForeignKey("purchase_order_lines.id"), nullable=False, unique=True),
        sa.Column("issuance_id", sa.String(36), sa.ForeignKey("purchasing_events.id"), nullable=False),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
    )


def downgrade():
    op.drop_table("decision_outcome_links")
