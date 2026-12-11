# Pilot subscriptions and manual billing

## Assign a plan

Subscription management is available in **Settings → Subscription and usage** to the verified owner whose subject exactly matches STOCKWISE_OPERATIONS_SUBJECT. It is enabled only when the workspace and membership catalog use the same dedicated database. Transition requests include the displayed revision. Refresh after a revision conflict.

Starter, Professional and Enterprise use configurable feature switches and resource limits. The bundled values are pilot policy examples. They do not define prices or guarantee capacity. To supply a full override, mount a read-only JSON file and set STOCKWISE_PLAN_DEFINITIONS_FILE in the API service. The file must define exactly starter, professional and enterprise. Each plan has integer fields stores, users, products, dataset_rows, training_jobs, storage_bytes and scheduled_reports, and booleans training, reporting and planning. Restart after changing policy. Existing unassigned workspaces retain their prior behavior and infrastructure limits.

Trial and active plans require a UTC end date. Access ends at the start of that date. Renew or upgrade by saving a new end date and plan. Suspension and expiry block new imports and controlled planning, training and reporting operations. Existing records, authorized exports, outstanding order and receipt workflows remain available. A downgrade leaves larger historical datasets and existing members in place. Limits apply to new dataset validation or activation, new members or re-enablement, newly admitted training jobs and additional enabled schedules. If too many report cadences remain enabled after a downgrade, only the first allowed cadences in daily, weekly, monthly order continue automatically.

## Usage and billing

- Stores, products and rows come from the reviewed dataset. A storeless dataset reports zero recorded stores.
- Enabled users come from persisted memberships. Seat checks run when a member is first admitted or re-enabled.
- Training jobs count accepted run records, including failures, since the start of the UTC month. Existing concurrency guards still apply.
- Storage counts retained original CSV bytes, including drafts. Derived artifacts and backup storage remain separate operational limits.
- Report usage counts enabled schedules. Manual report runs require the reporting feature but do not consume an enabled cadence slot.

Manual billing records store a currency, amount, period and operator reference. Reusing an identical reference returns the existing record. Changing its evidence yields a conflict. Payment confirmation is a separate, repeatable operator action and neither checks an external payment service nor changes subscription status. The owner sees the latest 25 records. No charges are initiated.

Migration 0021 adds protected tables without assigning a plan or modifying historical business rows. Use disposable verification before applying any migration. For a pre-0021 backup, restore with the matching application revision into an isolated destination before migrating forward.
