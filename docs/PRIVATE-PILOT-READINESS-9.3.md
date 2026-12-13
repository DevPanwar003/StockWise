# Phase 9.3 operator-assisted private-pilot readiness

**Customer access remains blocked.** Phase 9.2 was checkpointed at `63b3ce3`. This phase reuses the disposable mTLS, revocation, tenant isolation, benchmark, restore and rollback evidence. No new deployment or full regression run was performed.

| Gate | Status | Evidence or owner |
| --- | --- | --- |
| Local synthetic application and recovery | PASS | Phase 9.1 verified mTLS and revocation, restricted PostgreSQL, 61 restored rows and 49 verified files. Phase 8.12 verified compatible-schema image rollback. |
| Local image scanning | PASS | Phase 9.2 exact-image Trivy scan detected no critical/high findings and no secrets. This is scan evidence. |
| Remaining image risk and target digests | PARTIAL | Package-level triage below. Pin target digests and retain a per-CVE scan and reviewer disposition before access. |
| Private DNS, HTTPS and identity lifecycle | PARTIAL | Local rehearsal passed. Network/PKI and workspace operators must verify target DNS, transport, server/client certificates, enrollment and offboarding. |
| Staging encryption | BLOCKED | Local BitLocker status checks were denied. An authorized storage operator must map and attest every actual backing volume. |
| Independent offline recovery | BLOCKED | The local-copy simulation is verified. A separate custodian, independent storage and witnessed synthetic restore are still required. |

## Vulnerability triage

The retained exact-image counts are 28 medium, 12 low and 6 unknown. The API contributes 27 medium, all 12 low and all six unknown. Frontend/ingress contributes one medium. PostgreSQL returned zero findings in that scan. The retained API evidence identifies 45 package findings across libc6 (11), gcc-14-base, libgcc-s1, libgomp1 and libstdc++6 (seven each), liblzma5 (three), libssl3t64 (two) and libbz2-1.0 (one). Package findings can repeat the same CVE. The individual API CVE list and severity-to-package mapping were not retained, so no per-CVE disposition or fix availability is inferred.

| Priority | Applicability and required action |
| --- | --- |
| First remediation candidate | Nginx/ingress zlib `1.3.2-r1`, CVE-2026-4738. Alpine lists the fixed version as `1.4-r0`. The upstream record describes GDAL's bundled code. An applicable request path in this Nginx image has not been demonstrated. Retain the finding and prefer a supported patched image when selecting the target digest. Verify HTTPS, request handling and revocation after replacement. [Alpine](https://security.alpinelinux.org/vuln/CVE-2026-4738) · [Debian tracker](https://security-tracker.debian.org/tracker/CVE-2026-4738) |
| Review before target approval | Review API libc and OpenSSL findings first because they are foundational runtime libraries. Check the Debian affected version, exact package, reachable code and any vendor-supported fix. Evaluate compression findings against actual parsing features and untrusted inputs. Package presence alone does not establish reachability. |
| Routine unless evidence raises priority | Group the GCC runtime findings by CVE and source package. Shared-library exposure differs from compiler-only exposure. Keep applicable low findings in the supported patch cycle. Reclassify each unknown from vendor data and reachable behavior before sign-off. Escalate any reachable, materially exploitable path. Avoid unrelated upgrades. |

## Read-only storage checks for the authorized administrator

Manually open an administrator PowerShell session. To verify the local temp drive first, run:

```powershell
$drive = (Get-Item -LiteralPath ([IO.Path]::GetTempPath())).PSDrive.Root.TrimEnd('\')
Get-BitLockerVolume -MountPoint $drive |
  Select-Object MountPoint,VolumeStatus,EncryptionPercentage,ProtectionStatus,EncryptionMethod
manage-bde -status $drive
```

For the actual staging topology, run `docker volume inspect --format '{{.Name}} {{.Driver}} {{.Mountpoint}}' APPROVED_DB_VOLUME APPROVED_ARTIFACT_VOLUME`. Correlate named Docker Desktop volumes with the configured Linux disk image; correlate bind mounts with their actual host paths. Include the database, artifacts, backup, plaintext staging and swap/scratch in the mapping. For each existing representative file, including the Docker disk image when applicable:

```powershell
$file = 'X:\approved\actual-existing-backing-file'
$volume = Get-Volume -FilePath $file
$volume | Select-Object DriveLetter,Path,FileSystem,HealthStatus
$mount = if ($volume.DriveLetter) { "$($volume.DriveLetter):" } else { $volume.Path }
if (-not $mount) { throw 'Backing mount unresolved' }
Get-BitLockerVolume -MountPoint $mount |
  Select-Object MountPoint,VolumeStatus,EncryptionPercentage,ProtectionStatus,EncryptionMethod
manage-bde -status $mount
```

For a Linux target, repeat for each approved directory and use the returned mapper name in the last command:

```sh
findmnt --target /approved/staging --output TARGET,SOURCE,FSTYPE
lsblk -o NAME,TYPE,FSTYPE,PKNAME,MOUNTPOINTS
swapon --show=NAME,TYPE
sudo cryptsetup status APPROVED_MAPPER_NAME
```

For BitLocker, require `FullyEncrypted`, `100` percent, and protection `On` on each mapped backing volume. For Linux, verify the complete mount-to-encryption mapping and active encryption. Unresolved mappings, access denial or unknown swap protection leave the gate open. Share only a redacted status table; keep recovery keys and secret paths private. [BitLocker cmdlet](https://learn.microsoft.com/en-us/powershell/module/bitlocker/get-bitlockervolume) · [manage-bde status](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/manage-bde-status)

## Witnessed recovery and identity checks

1. Name a deployment operator, independent custodian and observer. The custodian keeps offline copies of the archive-encryption and manifest-signing keys separate from the archive and primary host. Record key identifiers, custody and recovery authorization without key material.
2. Restore a synthetic archive with primary keys unavailable. Supply only the independent recovery copies to temporary, restricted, encrypted staging. Use the documented decrypt and sealed-bundle restore workflow. Verify workspace identity, ledger balance, artifact hashes, saved forecast and a fresh export. Log elapsed time, snapshot boundary and both sign-offs. Clean up the temporary plaintext and recovered keys. [Recovery runbook](../deploy/RECOVERY.md)
3. Verify private DNS and transport from authorized and unauthorized clients. Verify the exact HTTPS hostname, trusted server chain, client CA and current CRL. Enroll an approved named test user by leaf DER fingerprint and least-privilege role. Deny missing/unregistered certificates and cross-workspace access.
4. Disable the test membership, verify session denial, revoke the leaf, publish the signed CRL and recreate ingress. Verify that the revoked leaf and prior cookie fail, and a separate authorized client still succeeds. Keep the current CRL during rollback. [Identity and offboarding procedures](../deploy/PRIVATE-PILOT-IDENTITY-RECOVERY.md)

**Decisions required.** Designate a private deployment host and its administrator, DNS/PKI and workspace operators, a distinct offline custodian, and the acceptable recovery time and data loss. Keep customer access disabled until those operators attest target storage, identity lifecycle, exact image risk and witnessed recovery.
