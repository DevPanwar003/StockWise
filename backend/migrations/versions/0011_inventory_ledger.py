"""Add explicit per-item ledger authority and external movement evidence."""
from alembic import op
import sqlalchemy as sa

revision = "0011_inventory_ledger"
down_revision = "0010_purchase_invoices"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("inventory_ledger_accounts",
                    sa.Column("stock_item_id", sa.String(36), sa.ForeignKey("stock_items.id"), primary_key=True),
                    sa.Column("opening_snapshot_id", sa.String(36), sa.ForeignKey("inventory_snapshots.id"), nullable=False),
                    sa.Column("opening_units", sa.BigInteger(), nullable=False),
                    sa.Column("cutoff_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("enabled", sa.Boolean(), nullable=False),
                    sa.Column("verified_through", sa.Date()),
                    sa.Column("revision", sa.Integer(), nullable=False),
                    sa.CheckConstraint("opening_units BETWEEN 0 AND 9007199254740991 AND revision > 0",
                                       name="ck_ledger_opening"))
    op.create_table("inventory_reconciliations",
                    sa.Column("request_id", sa.String(36), primary_key=True),
                    sa.Column("stock_item_id", sa.String(36), sa.ForeignKey("inventory_ledger_accounts.stock_item_id"),
                              nullable=False),
                    sa.Column("request_hash", sa.String(64), nullable=False),
                    sa.Column("verified_through", sa.Date(), nullable=False),
                    sa.Column("counted_units", sa.BigInteger(), nullable=False),
                    sa.Column("evidence_reference", sa.String(240), nullable=False),
                    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    with op.batch_alter_table("inventory_movements") as batch:
        batch.alter_column("receipt_line_id", existing_type=sa.String(36), nullable=True)
        batch.add_column(sa.Column("kind", sa.String(20), nullable=False, server_default="receipt"))
        batch.add_column(sa.Column("source_reference", sa.String(240)))
        batch.add_column(sa.Column("request_hash", sa.String(64)))
        batch.add_column(sa.Column("reverses_id", sa.String(36)))
        batch.create_foreign_key("fk_movement_reversal", "inventory_movements", ["reverses_id"], ["id"])
        batch.create_unique_constraint("uq_movement_reversal", ["reverses_id"])
        batch.create_unique_constraint("uq_movement_source", ["stock_item_id", "source_reference"])
        batch.create_check_constraint("ck_movement_source", "(receipt_line_id IS NOT NULL AND source_reference IS NULL) OR "
                                      "(receipt_line_id IS NULL AND source_reference IS NOT NULL AND request_hash IS NOT NULL)")
    op.execute(sa.text("UPDATE inventory_movements SET kind = 'receipt_correction' WHERE quantity_delta < 0"))


def downgrade():
    conn = op.get_bind()
    if conn.execute(sa.text("select 1 from inventory_ledger_accounts limit 1")).first():
        raise RuntimeError("Ledger history exists. Downgrade would discard inventory evidence.")
    with op.batch_alter_table("inventory_movements") as batch:
        batch.drop_constraint("ck_movement_source", type_="check")
        batch.drop_constraint("uq_movement_source", type_="unique")
        batch.drop_constraint("uq_movement_reversal", type_="unique")
        batch.drop_constraint("fk_movement_reversal", type_="foreignkey")
        for field in ("reverses_id", "request_hash", "source_reference", "kind"):
            batch.drop_column(field)
        batch.alter_column("receipt_line_id", existing_type=sa.String(36), nullable=False)
    op.drop_table("inventory_reconciliations")
    op.drop_table("inventory_ledger_accounts")
