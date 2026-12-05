# Workspace isolation

StockWise resolves the verified gateway issuer and subject against the membership catalog. A principal has one enabled workspace binding. Sessions retain that binding, and disabling or reassigning membership blocks the existing session on its next request.

Each workspace has its own database, runtime database role, application routers, worker instances and artifact root. Database-local foreign keys and unique constraints preserve existing identifiers and cannot reference another workspace database. Revision 0018 backfills a fixed tenant ID on existing business rows and adds workspace identity and membership records. PostgreSQL adds foreign keys to that database's workspace identity and forces row-level policies on business tables. Artifact roots must be disjoint. Existing cache keys incorporate local artifact paths or their data index. Replenishment receipts are signed by the workspace router instance that issues them.

## Legacy migration preparation

Take a coordinated database and artifact backup before an operator-approved migration. Migration 0018 preserves existing business IDs, audit events and artifact paths. Existing sessions are invalidated. Prepare a dedicated migration owner and separate runtime role before migrating. For Compose, run the secret setup script before provisioning the stack. Existing PostgreSQL volumes do not rerun initialization scripts. Have a database administrator provision the restricted stockwise_runtime login manually in that case. Keep its grants limited to this database and its schema. The migration uses STOCKWISE_DB_RUNTIME_ROLE to grant table and sequence permissions. The application refuses a PostgreSQL role with ownership or bypass privileges.

After migration, an operator using the catalog owner provisions existing verified gateway subjects using parameterized equivalents of this statement. See [workspace roles](ACCESS-CONTROL.md) to assign an Owner:

    INSERT INTO tenant_memberships (issuer, subject, tenant_id, enabled)
    VALUES (:verified_issuer, :verified_subject, '00000000-0000-4000-8000-000000000001', true);

Keep the issuer and subject exactly as asserted by the trusted gateway. The runtime role can read the catalog and cannot modify membership. Back up the catalog alongside business records and filesystem artifacts. Restore them together. Use a tested pre-migration backup for rollback.

Production binds only the legacy workspace. The workspace selector only lists served memberships. Production second-workspace activation and self-service registration are disabled. See [operator-approved onboarding](ONBOARDING.md). SQLite is supported for isolated tests and has database and file separation plus fixed-tenant checks. PostgreSQL supplies row-level security and the restricted-role boundary.
