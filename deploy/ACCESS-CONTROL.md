# Workspace roles and accountability

The API resolves the role from the enabled server-side membership on every authenticated request. Client-provided role or tenant headers have no authority. Protected routes need an explicit permission assignment. Export permissions apply to server downloads and export endpoints. Users who can read rendered data can still copy it.

| Role | Capabilities |
| --- | --- |
| Viewer | Read workspace records, analytics, reports and existing decisions. |
| Analyst | Viewer access plus proposals, advisory planning, model training and selection, and exports. |
| Manager | Analyst access plus data publication, procurement drafts, decision review, execution, alert administration and schedule controls. |
| Owner | Manager access plus workspace membership administration and access audit. |

Planning, decision review and execution are separately enforced. Managers and owners may hold both review and execution permissions. Approval records intent and never runs procurement or inventory operations. Scheduled work continues under its existing system workflow. The authenticated requests to configure or trigger that work are attributed.

## Bootstrap and migration

Apply revision 0019 as the existing migration owner with STOCKWISE_DB_RUNTIME_ROLE set to the restricted runtime role. Legacy memberships start as Manager and existing sessions require a new sign-in. An operator must explicitly promote a verified enabled member to Owner using the catalog migration role. StockWise does not infer owners. Owners can update or revoke existing members in Settings. They cannot manage another tenant or remove the final enabled owner. Owners may issue identity-bound employee invitations. Operators approve new businesses and their initial Owner. See [operator-approved onboarding](ONBOARDING.md). Role or enabled-state changes invalidate older sessions on the next request.

## Audit

Settings shows the latest privileged request attempts, with the verified gateway subject, tenant, issuer, action template, UTC time and request ID. Requests are recorded before the handler runs. An audit entry does not certify success or a business transaction. Existing business audit logs keep their original attribution. The PostgreSQL runtime can append and read locally scoped audit rows. It cannot modify or delete them. Workspace logs contain subject identifiers and should remain private.
