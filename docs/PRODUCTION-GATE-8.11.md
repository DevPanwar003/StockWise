# Phase 8.11 infrastructure verification

**Production and customer access remain blocked.** Local verification used only synthetic data and uniquely named Docker resources. Phase 8.10 was checkpointed locally as `72d5f56`. This report is the only Phase 8.11 repository change.

| Gate | Local rehearsal | Target infrastructure |
| --- | --- | --- |
| Docker Linux engine | **PASS**. Started the installed Docker Desktop. Linux Engine 29.9.3 responded. Existing projects, volumes and tags were left intact. | **BLOCKED**. A target host has not been designated. |
| PostgreSQL migrations and isolation | **PASS**. PostgreSQL 17.12, separate migration/runtime roles, RLS, cross-workspace denial, worker and artifact isolation, migration preservation, subscription limits and owner concurrency passed. The freshly built Compose migration service exited successfully. | **BLOCKED**. Target database identity, role grants and storage are unverified. |
| Backup and restore | **PASS**. The existing coordinated PostgreSQL drill restored the synthetic database and artifacts and exercised failure rollback, ledger and export evidence. | **BLOCKED**. No target restore destination or agreed recovery objectives. |
| Deployment rollback | **PARTIAL**. An invalid CRL made the fresh Nginx deployment unavailable. Recreating ingress with the last valid CRL restored readiness and preserved memberships and revocation. Database failure rollback passed separately. A binary-version rollback was outside this drill. | **BLOCKED**. Rehearse rollback to the pinned prior image set and recover the paired database/artifact snapshot on the target. |
| Nginx HTTPS and authentication | **PASS**. Fresh deployment images and the repository Compose overlay served HTTPS on the sole loopback-published port. A verified identity signed in. Forged headers and cross-origin writes were denied. | **BLOCKED**. Customer ingress, identity enrollment and network exposure are unverified. |
| mTLS certificate revocation | **PASS**. A valid enrolled leaf signed in, then the same leaf and its existing cookie were rejected after CRL replacement and ingress recreation. Another enrolled leaf remained usable. The rollback retained revocation. | **BLOCKED**. Repeat with the target CA, managed clients and operator revocation process. |
| Encrypted staging | **BLOCKED**. Authenticated archive encryption passed. No dedicated encryption-backed staging volume was supplied or verified. | **BLOCKED**. Verify encryption for database, artifact, backup and plaintext staging volumes. |
| Independent offline key recovery | **PARTIAL**. Phase 8.10 recovered from a local operator-copy simulation. The fresh coordinated restore exercised wrong-key and tamper rejection. | **BLOCKED**. An independent custodian must restore with primary key access denied using an actual offline copy. |

## Evidence and remaining checks

Eleven targeted backend checks passed in two fresh runs. Ten were PostgreSQL cases that had previously been skipped in the default suite. One was the SQLite migration-preservation case. The synthetic INR integration and capacity checks retained their prior disposable PostgreSQL evidence. The optional XGBoost cases remain outside the deployed image. Phase 8.10 HTTPS and archive evidence was reused. No regression suite was repeated.

The API, frontend and PostgreSQL deployment images built from the current Dockerfiles. The initial cached API image predated the certificate signer. That fixture mismatch was resolved by building uniquely tagged images. No deployment or application code defect required a change.

Before customer access, assign the target operator and independent recovery custodian. Verify the exact target ingress and restricted database identities, encrypted staging and offline recovery. Pin and review the actual deployment image digests and rehearse image-version rollback with a consistent database and artifact snapshot. Record results and require explicit approval before opening one private workspace.
