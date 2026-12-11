"""PostgreSQL COPY-based recovery for one dedicated StockWise workspace."""
import hashlib

from psycopg import sql
from sqlalchemy import inspect, text

from .artifact_paths import open_artifact
from .recovery_bundle import CHUNK

CATALOG_SCOPE = {"tenants": "id", "tenant_memberships": "tenant_id", "tenant_businesses": "tenant_id"}
EXCLUDED = {"alembic_version", "application_sessions", "tenant_invitations"}
SEEDS = {"workspace_identity": 1, "workspace_dataset": 1, "monitoring_schedule": 4, "tenants": 1, "tenant_businesses": 1}
TABLES = frozenset("""
    active_inventory alert_events alerts dataset_stock_mappings dataset_versions
    decision_events decision_outcome_links decisions goods_receipt_lines goods_receipts
    inventory_ledger_accounts inventory_movements inventory_reconciliations inventory_snapshots
    invoice_receipt_allocations model_runs monitoring_runs monitoring_schedule planning_forecasts
    purchase_invoice_lines purchase_invoices purchase_order_lines purchase_orders purchasing_events
    report_snapshots scenario_runs stock_items supplier_items suppliers workspace_dataset
    workspace_access_audit workspace_identity tenants tenant_memberships tenant_businesses
    workspace_subscriptions manual_billing_records integration_imports
""".split())


def qualified(name):
    return sql.Identifier("public", name)


def describe(connection, tenant):
    if connection.dialect.name != "postgresql":
        raise ValueError("Recovery requires a dedicated PostgreSQL workspace database.")
    if connection.scalar(text("SELECT tenant_id FROM public.workspace_identity WHERE singleton=1")) != tenant:
        raise ValueError("Database workspace identity does not match the requested tenant.")
    inspector = inspect(connection)
    actual = set(inspector.get_table_names(schema="public"))
    if actual != TABLES | EXCLUDED:
        raise ValueError("Database table inventory is outside the supported recovery schema.")
    ordered = inspector.get_sorted_table_and_fkc_names(schema="public")
    if any(name is None and constraints for name, constraints in ordered):
        raise ValueError("Recovery schema has unreviewed foreign-key cycles.")
    return [name for name, _ in ordered if name in TABLES]


def revision(connection):
    return connection.execute(text("SELECT version_num FROM public.alembic_version")).scalar_one()


def lock_scope(cursor, tables, mode):
    cursor.execute("SET LOCAL lock_timeout = '5s'")
    cursor.execute(sql.SQL("LOCK TABLE {} IN " + mode + " MODE").format(
        sql.SQL(", ").join(map(qualified, sorted(set(tables) | (EXCLUDED - {"alembic_version"}))))
    ))


def selection(table, tenant):
    query = sql.SQL("SELECT * FROM {}").format(qualified(table))
    if table in CATALOG_SCOPE:
        query += sql.SQL(" WHERE {} = {}").format(sql.Identifier(CATALOG_SCOPE[table]), sql.Literal(tenant))
    return query


def dump_table(cursor, table, tenant, destination):
    query = sql.SQL("COPY ({}) TO STDOUT").format(selection(table, tenant))
    with destination.open("xb") as stream, cursor.copy(query) as copy:
        while block := copy.read():
            stream.write(block)
    cursor.execute(sql.SQL("SELECT count(*) FROM ({}) rows").format(selection(table, tenant)))
    return cursor.fetchone()[0]


def restore_table(cursor, table, source, evidence):
    digest = hashlib.sha256()
    size = 0
    with open_artifact(source, "rb") as stream, cursor.copy(
        sql.SQL("COPY {} FROM STDIN").format(qualified(table))
    ) as copy:
        while block := stream.read(CHUNK):
            size += len(block)
            digest.update(block)
            copy.write(block)
    if evidence != {"sha256": digest.hexdigest(), "bytes": size}:
        raise ValueError("Table backup changed during restore.")


def count_rows(cursor, table):
    cursor.execute(sql.SQL("SELECT count(*) FROM {}").format(qualified(table)))
    return cursor.fetchone()[0]


def fresh_target(cursor, tables):
    for table in sorted(set(tables) | {"application_sessions", "tenant_invitations"}):
        if count_rows(cursor, table) != SEEDS.get(table, 0):
            raise ValueError("Recovery requires a freshly migrated, unused target database.")
    cursor.execute("""SELECT EXISTS (
        SELECT 1 FROM public.monitoring_schedule WHERE configuration::text <> '{}' OR next_at IS NOT NULL
        UNION ALL SELECT 1 FROM public.tenant_businesses WHERE name <> 'Retail workspace'
            OR owner_subject IS NOT NULL OR database_claim IS NOT NULL OR artifact_claim IS NOT NULL
        UNION ALL SELECT 1 FROM public.workspace_dataset WHERE active_version IS NOT NULL
    )""")
    if cursor.fetchone()[0]:
        raise ValueError("Target database contains configured workspace state.")


def owned_sequences(cursor, tables):
    cursor.execute("""
        SELECT s.relname, q.seqincrement
          FROM pg_class s JOIN pg_namespace n ON n.oid=s.relnamespace
          JOIN pg_sequence q ON q.seqrelid=s.oid
          JOIN pg_depend d ON d.objid=s.oid AND d.deptype IN ('a','i')
          JOIN pg_class t ON t.oid=d.refobjid
         WHERE n.nspname='public' AND t.relname = ANY(%s)
    """, (tables,))
    return dict(cursor.fetchall())


def sequence_positions(cursor, tables):
    positions = {}
    for name, increment in owned_sequences(cursor, tables).items():
        cursor.execute(sql.SQL("SELECT last_value,is_called FROM {}").format(qualified(name)))
        last, called = cursor.fetchone()
        positions[name] = last + increment if called else last
    return positions


def restart_sequences(cursor, tables, positions):
    if set(positions) != set(owned_sequences(cursor, tables)):
        raise ValueError("Sequence definitions differ from the recovery manifest.")
    for sequence, value in positions.items():
        if type(value) is not int:
            raise ValueError("Invalid recovery sequence checkpoint.")
        cursor.execute(sql.SQL("ALTER SEQUENCE {} RESTART WITH {}").format(qualified(sequence), sql.Literal(value)))


def rls_tables(cursor, tables):
    cursor.execute("""SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
         WHERE n.nspname='public' AND c.relname=ANY(%s) AND c.relforcerowsecurity""", (tables,))
    return [name for (name,) in cursor.fetchall()]


def restore_rows(cursor, tables, archive, manifest):
    forced = rls_tables(cursor, tables)
    for name in forced:
        cursor.execute(sql.SQL("ALTER TABLE {} NO FORCE ROW LEVEL SECURITY").format(qualified(name)))
    for table in reversed(tables):
        if table in SEEDS:
            cursor.execute(sql.SQL("DELETE FROM {}").format(qualified(table)))
    for table in tables:
        relative = f"db/{table}.copy"
        restore_table(cursor, table, archive / relative, manifest["files"][relative])
        if count_rows(cursor, table) != manifest["rows"][table]:
            raise ValueError("Restored row count differs from the recovery manifest.")
    restart_sequences(cursor, tables, manifest["sequences"])
    for name in forced:
        cursor.execute(sql.SQL("ALTER TABLE {} FORCE ROW LEVEL SECURITY").format(qualified(name)))
