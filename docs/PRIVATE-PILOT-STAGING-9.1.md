# Phase 9.1 private-pilot staging

Phase 9.0 was checkpointed at `ebe1480`. Cost incurred was ₹0. Published rc.2, the running local demo and existing Docker projects were preserved.

| Gate | Result | Evidence |
| --- | --- | --- |
| Host and private Compose | PASS | Docker Linux 29.9.3, 12 logical CPUs, 7.66 GiB Docker RAM, 15.81 GiB physical host RAM and 206.1 GiB free host storage. The Phase 9.0 override ran with disposable external volumes. Only ingress published an ephemeral loopback port. |
| Private DNS and HTTPS | PARTIAL | A process-scoped resolver mapped the synthetic private hostname to loopback. HTTPS validated the certificate hostname and trust chain. An actual private DNS server and managed client network were unavailable. |
| mTLS authentication and revocation | PASS | Enrolled identities signed in. Missing certificates were denied. Replacing the CRL rejected a revoked leaf with its previously valid cookie; the remaining identity retained access. |
| PostgreSQL role and tenant boundary | PASS locally | Runtime role was non-superuser without BYPASSRLS, dataset RLS was enabled and switching to an unauthorized workspace returned 403. Phase 8.11 two-workspace isolation evidence was reused. |
| Bounded concurrent workload | PASS | Two 4,000-row uploads plus validation took 0.558 s and 0.555 s. A 120-observation model run plus seven-day forecast took 1.122 s. Manual report generation took 3.896 s. All four ran concurrently against staging. Times include polling where applicable and describe one synthetic run. |
| Coordinated backup and restore | PASS | One focused PostgreSQL recovery test passed. The isolated drill restored 61 rows and verified 49 bundle files. Backup took 0.326 s and restore 0.578 s, excluding provisioning and cutover. Wrong-key and tamper rejection and failure rollback passed. |
| Deployment rollback | PASS locally | After an invalid CRL made ingress unavailable, restoring the current valid CRL recovered HTTPS. The active dataset, both validated uploads, exact forecast points and report survived. Phase 8.12 compatible-schema image-version rollback evidence was reused. |
| Offline key custody | PARTIAL | Synthetic archive recovery and prior local-copy recovery evidence apply. Independent off-host custody and a second-operator recovery remain unverified. |
| Encrypted staging volumes | BLOCKED | Windows denied the BitLocker status query and no designated encrypted staging mount was available. Archive encryption passed separately. |
| Customer pilot | BLOCKED | Target private DNS/network, cert enrollment and offboarding, encrypted storage, offline key custody, exact target image review and deployment sign-off remain open. |

## Resource measurements and limits

Docker stats sampled individual service peaks during the four-operation run. API 164.8 MiB and 14.38% CPU, PostgreSQL 53.49 MiB and 5.51%, signer 33.01 MiB and 0.61%, frontend 9.61 MiB and 0.20%, ingress 12.09 MiB and 0.70%. Percentages use Docker's per-core scale. Sampling can miss bursts and individual peaks can occur at different times. The three distinct images totalled about 1.09 GiB before shared-layer accounting. The separate 100,000-row recovery fixture measured 232.7 MiB peak Python process memory. These figures do not establish a smaller server minimum or sustained throughput.

The first staging attempt completed the workload and failed in the temporary Docker-statistics parser because Docker emitted units without spaces. The corrected rehearsal completed. No application, data or published refs were changed. All newly named staging containers, volumes and image tags were removed.
