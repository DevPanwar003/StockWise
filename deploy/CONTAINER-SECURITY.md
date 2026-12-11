# Phase 7.5A container verification

Trivy 0.77.0 scanned freshly built default Compose images using the database updated 2026-12-05 01:01 UTC. The API and Alembic migration use identical build inputs. Scans included OS and language packages. No findings were ignored. Counts represent affected package and advisory pairs.

| Deployment image | Initial critical / high | Final critical / high | Final total |
| --- | ---: | ---: | ---: |
| API and migration | 2 / 85 | 0 / 48 | 203 |
| Frontend | 0 / 4 | 0 / 0 | 4 |
| PostgreSQL | 1 / 29 | 0 / 0 | 0 |

The API and migration image retains Python 3.12 on Debian Trixie and applies available Debian updates during the build. The build removes unused setuptools and runs pip check. Both Alpine images apply available OpenSSL updates, clearing CVE-2026-107494 and CVE-2026-124709. PostgreSQL uses Alpine's su-exec and removes the bundled Go gosu executable, clearing its Go standard library findings, including CVE-2025-68121.

Smoke checks passed for the API image's isolated SQLite migration, readiness and unauthenticated API denial, Nginx configuration, and PostgreSQL initialization and querying as non-root UID 70. Optional XGBoost builds were outside this default deployment scan.

## Remaining findings

| API package group | High entries | Triage |
| --- | ---: | --- |
| util-linux family | 36 | CVE-2026-76642 and CVE-2026-78408 through CVE-2026-78410 involve privileged mount, namespace and cgroup operations. StockWise runs non-root with no-new-privileges and its API calls none of those tools. No Debian fix was listed. |
| SQLite | 3 | CVE-2026-119373, CVE-2026-119374 and CVE-2026-119379 involve FTS5 or session changesets. Compose uses PostgreSQL. StockWise's SQLite code uses neither feature. No Debian fix was listed. |
| ncurses | 4 | CVE-2025-69720 concerns terminal-library parsing. StockWise exposes no terminal service. No Debian fix was listed. |
| systemd libraries | 2 | CVE-2026-16742 concerns systemd-homed. The container runs Uvicorn without systemd-homed. No Debian fix was listed. |
| ACL and Perl | 2 | CVE-2026-54369 and CVE-2026-9538 concern ACL symlink handling and crafted Perl tar input. StockWise exposes CSV ingestion. No Debian fix was listed. |
| setuptools metadata | 1 | CVE-2025-47273 has a fix in 78.1.1. Trivy retained a record for 70.3.0. Merged filesystem and Python import checks found no setuptools package. The record remains in the count. |

The frontend has four medium findings. Trivy lists libexpat fixes at 2.11.0-r0 for CVE-2026-124317, CVE-2026-128241 and CVE-2026-134703, and zlib 1.4-r0 for CVE-2026-4738. API lower-severity findings remain included in the total. The exposure notes describe the default deployment and do not override scanner results. The unresolved high findings remain a production release gate pending vendor fixes or explicit risk review.

## Phase 7.5B minimal runtime

Trivy 0.77.0, with its database updated 2026-12-05 07:03 UTC, scanned the identical default API and migration image (sha256:6a3361fa11744a60f1880c4242f74272ef662e71ff2835073d910d52cd5996bd). No findings were ignored.

| API and migration | OS package records | Critical | High | Total |
| --- | ---: | ---: | ---: | ---: |
| Phase 7.5A slim Trixie | 88 | 0 | 48 | 203 |
| Phase 7.5B distroless Trixie | 22 | 0 | 7 | 68 |

The multi-stage build keeps Python 3.12 and the existing pinned scientific wheels. Distroless Debian 13 uses the same glibc distribution and avoids a Python-version change or a switch to musl. The final image has no shell, compiler, package managers or setuptools. Copied shared libraries retain their Debian package records for scanning. The builder also updates the older distroless OpenSSL package to Debian 3.5.10-1~deb13u1, clearing CVE-2026-107494 and CVE-2026-124709.

Restricted PostgreSQL migration and read-only API readiness passed, along with SQLite migrations and synthetic forecasting with NumPy 2.5.5, SciPy 1.18.1 and scikit-learn 1.9.1. Serialized artifacts produced valid predictions in the runtime. Pandas was absent from the baseline deployment. Pandas 3.1.2 passed a separate disposable compatibility probe with the deployed NumPy and remains outside the shipped image. Both runtime import checks and Trivy's package inventory confirmed setuptools is absent. The optional XGBoost image was outside this default-image verification.

| Remaining high findings | Vendor status and applicability |
| --- | --- |
| libsqlite3-0 3.46.1-7+deb13u2. CVE-2026-119373, CVE-2026-119374 and CVE-2026-119379. | Trivy lists no Debian fix. The findings involve FTS5 or SQLite session changesets. StockWise uses neither feature. Production Compose uses PostgreSQL. SQLite remains installed for supported local migrations. |
| libuuid1 2.41.5-0+deb13u1. CVE-2026-76642 and CVE-2026-78408 through CVE-2026-78410. | Trivy lists no Debian fix. It associates the Debian util-linux source advisories with libuuid1. The affected mount and namespace executables are absent. Python retains the UUID library. The workload runs non-root and the API drops privilege escalation. |

The unsuppressed scan also returned 40 medium, 18 low and 3 unknown findings across the retained GCC runtime libraries, libc6, libbz2, liblzma, libsqlite3, libssl and libuuid. Trivy lists no fixed Debian version for these entries, with two libssl fixes marked deferred. The seven high records remain a release gate pending vendor fixes or an explicit applicability review.

## Phase 7.7 fresh Compose scan

Trivy 0.77.0 used its database updated 2026-12-10 13:11 UTC. Default production Compose images were rebuilt with refreshed base references. API and migration had distinct image digests and were both scanned. No findings were suppressed.

| Image | Critical | High | Total |
| --- | ---: | ---: | ---: |
| API | 0 | 7 | 66 |
| Migration | 0 | 7 | 66 |
| Frontend | 0 | 0 | 1 |
| PostgreSQL | 0 | 0 | 0 |

The seven distinct findings above remain in libsqlite3-0 3.46.1-7+deb13u2 and libuuid1 2.41.5-0+deb13u1. The corresponding Debian 13 OSV records list no fixed version for any of the seven. The applicable features and execution boundaries remain as reviewed in Phase 7.5B. PostgreSQL's refreshed image uses Alpine 3.25. Trivy warned that its lifecycle list did not recognize the release. The vendor v3.25 security feed was reachable.

The shipped Compose stack passed fresh database bootstrap, restricted API readiness, SPA fallback, CSP and unauthenticated access denial. Current production gates are in [production readiness](PRODUCTION-READINESS.md).

## Phase 7.8 runtime findings

The API and migration services use the same backend Dockerfile and default runtime target. A refreshed build of that target used Trivy 0.77.0 with vulnerability data dated 2026-12-10 13:11 UTC. It reported zero critical and three high findings, down from seven highs. No findings were suppressed. The optional Python UUID1 accelerator was removed, and the package inventory confirmed libuuid1 was absent. UUID4, SQLite, pandas, NumPy, SciPy, scikit-learn, Alembic and the FastAPI module loaded in the final image.

The three remaining findings concern FTS5 or SQLite session changesets. StockWise uses neither feature and production uses PostgreSQL. SQLite remains in the image for supported local migrations. Debian 13 lists no fixed package for these SQLite findings or the four util-linux findings removed from the image. The refreshed compatible Debian runtime therefore leaves the SQLite findings open. A patched SQLite package with compatible Python bindings remains the next runtime gate.

| Package | Debian advisories |
| --- | --- |
| libsqlite3-0 | [CVE-2026-119373](https://osv.dev/vulnerability/DEBIAN-CVE-2026-119373), [CVE-2026-119374](https://osv.dev/vulnerability/DEBIAN-CVE-2026-119374), [CVE-2026-119379](https://osv.dev/vulnerability/DEBIAN-CVE-2026-119379) |
| libuuid1, removed | [CVE-2026-76642](https://osv.dev/vulnerability/DEBIAN-CVE-2026-76642), [CVE-2026-78408](https://osv.dev/vulnerability/DEBIAN-CVE-2026-78408), [CVE-2026-78409](https://osv.dev/vulnerability/DEBIAN-CVE-2026-78409), [CVE-2026-78410](https://osv.dev/vulnerability/DEBIAN-CVE-2026-78410) |

## Phase 8.1 PostgreSQL-only production runtime

The shared API and migration image omits the Python SQLite native extension and its Debian shared library. PostgreSQL is required in this image. Source-based development, testing and the isolated loopback demo still use SQLite. Missing database settings and explicit SQLite URLs fail at startup with a PostgreSQL configuration error.

A fresh unsuppressed Trivy 0.77.0 scan used vulnerability data updated 2026-12-11 01:20 UTC. The shared image moved from zero critical and three high findings to zero critical and zero high. The inventory reports no SQLite packages and direct runtime checks confirmed the SQLite extension and shared library are absent. Package metadata was retained. Trivy still reports 26 medium, 12 low and six unknown findings. Python, pandas, NumPy, SciPy, scikit-learn, SQLAlchemy, Alembic and psycopg imported successfully in the final image.

This closes the three production image SQLite findings. Target identity and HTTPS ingress, encrypted staging and operator key recovery remain separate production gates.

## Phase 8.2 triage

The unsuppressed backend image rescan reported zero critical, zero high, 26 medium, 12 low and six unknown findings. Of the 26 medium entries, 24 were listed against four binary packages from GCC 14. The other two were in libbz2 and OpenSSL. The six unknown entries were split between libc and liblzma. No fixed medium or low package was returned by the scan.

Prioritize vendor follow-up for OpenSSL, libc and compression libraries because they are reachable runtime components. Keep GCC runtime update monitoring in place because forecasting loads these libraries. Retain all findings in the deployment record and recheck the exact target image digests before approval.
