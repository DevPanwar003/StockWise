# Phase 8.12 final local pilot gates

**Local image rollback and coordinated recovery passed. Customer pilot and production access remain blocked.** The Phase 8.11 evidence was checkpointed as `e21d9b4`. No runtime changes were needed.

## PASS

- **Image-version rollback.** Built images from published `v0.9.0-rc.1` (`ef14153`) and current `main` (`e21d9b4`). Deployed the published images, upgraded to the candidate, then restored the published image IDs. API images switched `c67166635295` to `d3274d137191` and back. Frontend images switched `ce35eb489275` to `0b4a1031931d` and back. Verified the API, frontend, signer and ingress image IDs, restricted readiness and authenticated access at each stage.
- **Rollback consistency.** PostgreSQL stayed at `0022_business_integrations`. The active synthetic dataset and trained model remained usable; a draft created during the candidate run survived rollback. All 13 raw, processed and model file SHA-256 values matched the pre-rollback inventory. All seven forecast points and the model artifact version matched.
- **Coordinated restore.** A separate disposable PostgreSQL synthetic drill passed two targeted checks. It restored 61 rows and verified 49 bundle files. Backup took 0.557 s and restore took 1.283 s, excluding provisioning and cutover. The restored ledger, forecast, order, audit and worker behavior passed. Invalid old export evidence was rejected, fresh export succeeded, and injected failure rolled back database writes.
- **Encrypted archives.** Fresh archive authentication, wrong-key rejection and tamper detection passed in the synthetic recovery drill. Previously verified Nginx HTTPS, authentication, mTLS revocation, restricted roles and tenant isolation remain applicable.

## PARTIAL

- **Offline key recovery.** A retained local recovery copy was exercised with synthetic data. A separate operator recovering from independently held offline storage remains unverified.
- **Rollback scope.** Binary rollback used a compatible schema and artifact format. Coordinated restore exercised a fresh offline destination separately. No claim is made about binary rollback across incompatible migrations or measured production recovery time.

## BLOCKED

- **Encrypted staging volume.** Windows denied access to the disposable drive's BitLocker status. An encryption-backed target staging volume was unavailable. The archive test establishes authenticated ciphertext behavior.
- **Actual customer environment.** Target deployment host, private domain/DNS, TLS certificate chain and client CA/CRL, restricted database roles, encrypted storage, independently held recovery keys and customer identity enrollment remain unverified. Review the actual pinned deployment digests and record explicit sign-off before opening access.

Use the [deployment and rollback runbook](../deploy/LOCAL-PILOT-RUNBOOK.md) for the target checklist, migration and backup decisions and cutover checks. The first rehearsal reached the successful assertions but Windows rejected its Unicode summary line. The ASCII-output rerun finished successfully. The builds and temporary Compose deployments used synthetic data only. Existing demo resources were preserved.
