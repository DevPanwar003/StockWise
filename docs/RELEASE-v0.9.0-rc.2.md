# StockWise v0.9.0-rc.2 development candidate

**Development candidate only. Customer pilot and production deployment remain blocked.**

## Changes since rc.1

- Replenishment distinguishes invalid edits, blocked commitments and incomplete evidence from verified optimization. Command Center counts confirmed inbound once and withholds conflicting evidence.
- Planning reuses eligible fixed-origin forecast errors. The model-selection policy remains unchanged, and insufficient calibration still leaves safety stock or intervals unavailable.
- Overview separates validated workspace sales from illustrative USD figures. Shared currency controls preserve source-currency confirmation and recorded values. Display rounding leaves exports unchanged.

## Verification retained

Phase 8.9E verified 480 distinct backend passes, 30 Chrome workflow passes, 72 route checks, four Node isolation checks and a production build. Phases 8.10–8.12 verified local HTTPS and revocation, restricted PostgreSQL roles and recovery, and published-to-candidate-to-published image rollback on the same compatible schema. The recovery drill restored 61 database rows and verified 49 bundle files. Optional XGBoost and native TreeSHAP are outside this candidate.

## Private-pilot release gates

- [ ] Designate the deployment server, private DNS name, approved workspace, operator and independent recovery custodian.
- [ ] Pin and rescan exact target image digests. Verify private ingress, the TLS chain and client CA/CRL, named certificate enrollment, revocation, and restricted PostgreSQL roles.
- [ ] Verify encryption for data, artifact, backup and plaintext staging volumes. Demonstrate independent offline key recovery with primary key access denied.
- [ ] Restore a paired database and artifact snapshot and rehearse rollback in the target topology. Set recovery objectives and obtain explicit sign-off before enabling named customer access.

See the [pilot checklist and rollback runbook](../deploy/LOCAL-PILOT-RUNBOOK.md) and [local gate evidence](PRODUCTION-GATE-8.12.md). Public registration and second-workspace production activation remain disabled.
