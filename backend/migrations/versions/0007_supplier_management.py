"""Add persistent supplier and exact stock identity mappings."""
from alembic import op
import sqlalchemy as sa

revision = "0007_supplier_management"
down_revision = "0006_inventory_snapshots"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("stock_items", sa.Column("id", sa.String(36), primary_key=True),
                    sa.Column("code", sa.String(120), nullable=False, unique=True),
                    sa.CheckConstraint("length(trim(code)) > 0", name="ck_stock_code"))
    op.create_table("dataset_stock_mappings",
                    sa.Column("dataset_version", sa.Integer(), sa.ForeignKey("dataset_versions.version"), primary_key=True),
                    sa.Column("product", sa.Text(), primary_key=True),
                    sa.Column("store_key", sa.Text(), primary_key=True),
                    sa.Column("stock_item_id", sa.String(36), sa.ForeignKey("stock_items.id"), nullable=False),
                    sa.UniqueConstraint("dataset_version", "stock_item_id", name="uq_dataset_stock_item"),
                    sa.CheckConstraint("length(trim(product)) > 0", name="ck_mapping_product"))
    op.create_table("suppliers", sa.Column("id", sa.String(36), primary_key=True),
                    sa.Column("code", sa.String(120), nullable=False, unique=True),
                    sa.Column("name", sa.String(200), nullable=False),
                    sa.Column("archived", sa.Boolean(), nullable=False, server_default=sa.false()),
                    sa.CheckConstraint("length(trim(code)) > 0 AND length(trim(name)) > 0", name="ck_supplier_names"))
    op.create_table("supplier_items",
                    sa.Column("id", sa.String(36), primary_key=True),
                    sa.Column("supplier_id", sa.String(36), sa.ForeignKey("suppliers.id"), nullable=False),
                    sa.Column("stock_item_id", sa.String(36), sa.ForeignKey("stock_items.id"), nullable=False),
                    sa.Column("supplier_sku", sa.String(120), nullable=False),
                    sa.Column("unit", sa.String(20), nullable=False),
                    sa.Column("currency", sa.String(3), nullable=False),
                    sa.Column("unit_cost", sa.Numeric(8, 2), nullable=True),
                    sa.Column("pack_size", sa.Integer(), nullable=False),
                    sa.Column("minimum_order", sa.Integer(), nullable=True),
                    sa.Column("max_order", sa.Integer(), nullable=True),
                    sa.Column("lead_days", sa.Integer(), nullable=True),
                    sa.Column("archived", sa.Boolean(), nullable=False, server_default=sa.false()),
                    sa.UniqueConstraint("supplier_id", "supplier_sku", name="uq_supplier_sku"),
                    sa.CheckConstraint("length(trim(supplier_sku)) > 0 AND length(trim(unit)) > 0", name="ck_supplier_item_labels"),
                    sa.CheckConstraint("length(currency) = 3 AND upper(currency) = currency", name="ck_supplier_currency"),
                    sa.CheckConstraint("unit_cost BETWEEN 0 AND 100000", name="ck_supplier_cost"),
                    sa.CheckConstraint("pack_size BETWEEN 1 AND 1000000", name="ck_supplier_pack"),
                    sa.CheckConstraint("minimum_order BETWEEN 1 AND 1000000", name="ck_supplier_minimum"),
                    sa.CheckConstraint("max_order BETWEEN 0 AND 1000000", name="ck_supplier_maximum"),
                    sa.CheckConstraint("lead_days BETWEEN 1 AND 365", name="ck_supplier_lead"))
    op.create_index("ix_supplier_items_stock", "supplier_items", ["stock_item_id"])


def downgrade():
    op.drop_table("supplier_items")
    op.drop_table("suppliers")
    op.drop_table("dataset_stock_mappings")
    op.drop_table("stock_items")
