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
