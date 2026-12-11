# Operator-approved onboarding

Phase 7.4 prepares a business for activation. Production still serves only the legacy workspace. Public registration and production activation of an additional tenant are disabled.

1. Verify the intended Owner's exact gateway issuer and subject. Record them in a registration JSON with name, industry, currency, timezone (IANA), locale (such as en-IN), region (two uppercase letters), owner_issuer and owner_subject.
2. Allocate an empty dedicated PostgreSQL database and a dedicated restricted runtime login. Grant CONNECT only to that workspace's roles. Select a new workspace UUID and an empty artifact root disjoint from every existing workspace. Keep the database and paths private.
3. From the backend directory, use the catalog owner's existing local configuration, plus STOCKWISE_PROVISION_OWNER_URL and STOCKWISE_PROVISION_RUNTIME_URL for the prepared database. Run:

   ```sh
   python -m stockwise.provisioning <workspace-uuid> <registration.json> <artifact-root>
   ```

The command reserves the approved inputs, initializes the dedicated database and artifact root, and records one initial Owner membership. The new workspace remains inactive. Its database is ready for the existing workspace workers when a later phase authorizes activation. Repeat the same command after a partial failure. It verifies the resource identity before resuming and refuses attempts to reuse another registration's database or root. Operators retain control of database and role allocation. Revision 0020 preserves the legacy workspace and existing memberships and adds the profile, invitation and multi-workspace membership schema.

In a served workspace, Settings shows import progress and links directly to Data Center. Owners can create 24-hour codes for an exact verified gateway subject in the Manager, Analyst or Viewer role. Share the code privately. The employee enters it in the StockWise login screen after signing into the gateway. Only the digest is stored. A consumed, expired or unauthorized code cannot grant access. New Owner assignment remains a separate authorized action.

The workspace selector lists only served workspaces where the verified principal has an enabled membership. Switching rotates the session cookie and reloads the application to clear local workspace views. Business locale, timezone and currency are metadata. They leave historical currencies and UTC schedule semantics intact.

## Single-workspace pilot checklist

1. Use Settings → Business onboarding to review the operator-approved registration profile. The guided form prepares an INR example and downloads the entered operator registration for the existing provisioning command. Store IDs come from the active sales mapping. Keep the same IDs, case and leading zeroes in inventory and product mappings. Choose a consistent quantity unit across sources.
2. Download the sales and inventory templates. Upload, review the column mapping and quality results, and explicitly activate. An identical sales file reopens the existing version. Remapping explicitly creates a new version. An equivalent inventory CSV review with the same store mapping and snapshot date reopens the existing review without changing active stock.
3. Use the product and supplier worksheets in Business imports to review and apply exact mappings and terms. Enter quote currency and quantities in the agreed unit.
4. Use Data readiness to check current 30-day forecast, stock and priced supplier-term coverage. The check reuses the Command Center's 20-series evidence limit. Narrow larger scopes by exact product or store. The workspace currency does not declare or convert sales currency.
5. In a new isolated synthetic preview, run the seeder with the preview URL followed by `--india` for separate INR-priced records. Existing USD demo data is left unchanged. The seeder verifies forecast coverage, inventory risk, replenishment and Command Center revenue.

Forecast and inventory readiness do not approve or issue a purchase order. Keep the current production infrastructure gates in place.

## Bulk and incremental business imports

Open **Data Center → Business imports** after activating sales. Product and supplier worksheets use the templates from Settings. Apply product mappings first. Preserve exact product and store identifiers, including leading zeroes. Use the same unit in the matching supplier worksheet and declare its currency explicitly. Inspect the first eight records and row-specific errors before applying. A conflicting record blocks all changes. Fix the file and preview again. Exact reruns return the existing receipt. The applied history stores counts and workspace version, without retaining worksheet source rows.

For incremental sales, start from a reconciled daily dataset with a unique date/product/store key. The increment uses the same column names and mapping. Column order may differ. Identical records are ignored. Conflicting values require an explicitly corrected replacement dataset. A successful increment creates a combined draft. Validate and activate it separately. A draft whose base is no longer active must be reconciled again. Activating a new sales version does not carry forward forecasts, stock snapshots or product mappings automatically. Revalidate those dependencies before planning purchases.

For inventory, select reconciliation against the active recorded snapshot. Only the listed exact series are replaced. Untouched rows keep their original values and date. Supply a full row for every changed series, including current inbound evidence where applicable. A different count date requires a complete new snapshot. Incremental drafts must be activated explicitly. A change to the base snapshot blocks a stale draft. Simulated snapshots cannot serve as the base for recorded inventory.

Workflow links guide users from readiness and forecasts to stock risk, replenishment, human decision review, purchase orders, receipts, invoices and reporting. Links never execute actions. Draft orders, issue actions, receipt posting and invoice posting continue to require their existing explicit controls. Report revenue requires an explicit statement of the currency in the imported sales data.

The adapter contract accepts bounded source records and keeps decoding separate from validation and persistence. The only adapter shipped here reads local CSV files. No live POS, ERP or accounting connections are configured.
