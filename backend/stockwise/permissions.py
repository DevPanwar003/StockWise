"""Explicit server-side allowlist. New routes require a permission decision."""
READ = "read"
PLAN = "plan"
EXPORT = "export"
TRAIN = "train"
DATA = "data"
PROCURE = "procure"
EXECUTE = "execute"
APPROVE = "approve"
OPERATE = "operate"
SCHEDULE = "schedule"
ADMIN = "admin"

BASE = frozenset({READ})
ANALYST = BASE | {PLAN, EXPORT, TRAIN}
MANAGER = ANALYST | {DATA, PROCURE, EXECUTE, APPROVE, OPERATE, SCHEDULE}
ROLES = {"owner": MANAGER | {ADMIN}, "manager": MANAGER, "analyst": ANALYST, "viewer": BASE}
AUDITED = frozenset({EXPORT, TRAIN, DATA, PROCURE, EXECUTE, APPROVE, OPERATE, SCHEDULE, ADMIN})


def _rules(method, permission, paths):
    return {(method, path): permission for path in paths.split()}


POLICY = {
    **_rules("GET", READ, """
        /api/datasets /api/datasets/{dataset_id} /api/forecasts /api/insights /api/inventory-snapshots
        /api/inventory-snapshots/{snapshot_id} /api/models/runs /api/models/runs/{run_id}
        /api/models/runs/{run_id}/forecast /api/alerts /api/alerts/{identifier}
        /api/reports /api/reports/schedules /api/reports/{identifier} /api/operations
        /api/operations/outcomes/{decision_id} /api/decisions /api/decisions/{identifier}
        /api/monitoring /api/replenishment /api/suppliers /api/suppliers/terms
        /api/suppliers/{supplier_id}/items /api/purchase-orders /api/purchase-orders/{order_id}
        /api/purchase-orders/{order_id}/receipts /api/purchase-orders/{order_id}/invoices /api/inventory-ledger
        /api/scenarios /api/scenarios/{identifier}
    """),
    **_rules("POST", READ, """
        /api/command-center /api/analytics/demand /api/analytics/demand/options /api/analytics/demand/records
        /api/analytics/statistical /api/features/studio /api/forecasts /api/forecasts/models
        /api/insights /api/insights/classification /api/insights/inventory-policy /api/insights/stock-review
        /api/insights/supplier-comparison /api/insights/financial /api/insights/recommendations
        /api/insights/model /api/inventory-risk /api/supplier-performance /api/scenarios/compare
    """),
    **_rules("POST", PLAN, """
        /api/forecasts/save /api/replenishment /api/replenishment/budget-scenarios /api/multi-supplier /api/stock-transfers
        /api/scenarios/simulate /api/scenarios/{identifier}/save /api/decisions/preview /api/decisions
    """),
    **_rules("GET", EXPORT, "/api/datasets/{dataset_id}/original /api/reports/{identifier}/csv /api/operations/csv"),
    **_rules("POST", EXPORT, "/api/replenishment/export"),
    **_rules("POST", TRAIN, "/api/models/runs /api/models/runs/{run_id}/selection"),
    **_rules("POST", DATA, """
        /api/datasets /api/datasets/incremental /api/datasets/{dataset_id}/remap /api/datasets/{dataset_id}/validate
        /api/datasets/{dataset_id}/activate /api/inventory-snapshots /api/inventory-snapshots/preview
    """),
    **_rules("POST", PROCURE, """
        /api/suppliers /api/suppliers/mappings /api/suppliers/{supplier_id}/items /api/integrations/preview /api/integrations/apply
        /api/purchase-orders /api/replenishment/convert
        /api/purchase-orders/{order_id}/receipts /api/purchase-orders/{order_id}/invoices
    """),
    **_rules("PUT", PROCURE, """
        /api/suppliers/{supplier_id} /api/suppliers/{supplier_id}/items/{terms_id} /api/purchase-orders/{order_id}
        /api/purchase-orders/{order_id}/receipts/{receipt_id} /api/purchase-orders/{order_id}/invoices/{invoice_id}
    """),
    **_rules("POST", EXECUTE, """
        /api/purchase-orders/{order_id}/transition /api/purchase-orders/{order_id}/receipts/{receipt_id}/post
        /api/purchase-orders/{order_id}/receipts/{receipt_id}/correct /api/purchase-orders/{order_id}/invoices/{invoice_id}/post
        /api/purchase-orders/{order_id}/invoices/{invoice_id}/credit
        /api/inventory-ledger/open /api/inventory-ledger/movements /api/inventory-ledger/reconcile
        /api/inventory-snapshots/selection /api/operations/outcomes/{decision_id}
    """),
    **_rules("POST", APPROVE, "/api/decisions/{identifier}/review"),
    **_rules("POST", OPERATE, "/api/alerts/evaluate /api/alerts/{identifier}/transition"),
    **_rules("PUT", SCHEDULE, "/api/monitoring /api/reports/schedules/{cadence}"),
    **_rules("POST", SCHEDULE, "/api/monitoring/run /api/reports/schedules/{cadence}/run"),
    **_rules("GET", ADMIN, "/api/security/memberships /api/security/audit /openapi.json /docs /docs/oauth2-redirect /redoc"),
    **_rules("PUT", ADMIN, "/api/security/memberships"),
    **_rules("POST", ADMIN, "/api/onboarding/invitations /api/system-operations/jobs/{job_id}/release"),
    **_rules("GET", ADMIN, "/api/system-operations"),
    **_rules("GET", READ, "/api/onboarding /api/onboarding/readiness /api/subscription /api/integrations/history"),
    **_rules("PUT", ADMIN, "/api/subscription /api/subscription/billing/{bill_id}/confirm"),
    **_rules("POST", ADMIN, "/api/subscription/billing"),
}
