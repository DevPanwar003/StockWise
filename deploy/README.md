# Deployment

## Local production stack

Configure the [authenticated HTTPS gateway](AUTHENTICATION.md) and review [workspace membership and migration](TENANCY.md) and [production security controls](SECURITY.md) first. Run from the repository root with Docker Engine and Compose v2:

```sh
node scripts/setup-secrets.mjs
docker compose up --build --wait
node scripts/smoke.mjs http://127.0.0.1:8080
```

The setup script generates separate bootstrap, migration-owner and runtime-role passwords. On POSIX hosts it uses a private directory so non-root containers can read their individual file mounts without exposing the secret to other host users. On Windows, keep the workspace and secret directories restricted to your account. Secrets are excluded from Docker build contexts and Git. The PostgreSQL bootstrap account creates a migration owner and a restricted runtime role. The API receives only the runtime credential.

The frontend is the only published Compose service. It binds to loopback. The API and database share an internal network. The frontend and API use non-root images at runtime, read-only container root filesystems, writable temporary mounts, and bounded local Docker logs. The backend uses a single worker. The one-shot migration service completes before the API starts. Both the API and frontend check readiness.

## Synthetic demonstration

Use the disposable loopback preview described in the [README](../README.md#local-development). Compose always requires authentication, including when read-only mode is enabled.

## Operations

- `GET /api/health/live` checks process liveness. `GET /api/health/ready` checks database tables and artifact storage access. Keep health checks private if deploying through a managed gateway.
- Log output is available through `docker compose logs --tail=150 api`. Error responses carry a request ID. Avoid placing private identifiers, credentials, or tokens in query strings.
- The `postgres_data` volume stores PostgreSQL data. The `artifact_data` volume stores raw, normalized, and model files. Back them up as a coordinated pair during a maintenance window with writes suspended. A successful restore must include both. See the [tenant-scoped recovery runbook](RECOVERY.md) for offline backups, retention, health checks and restore drills.
- The PostgreSQL init script runs when the database volume is first initialized. Changing a secret file later requires updating the corresponding database role password and restarting the dependent services.
- Rebuild and rerun smoke and advisory checks when changing application dependencies or upstream base images.

The verification host had no Docker daemon. Compose configuration was validated, and the runtime checks that require Docker are listed in [release verification](../docs/RELEASE.md).

For private certificate-based HTTPS ingress, use the [mutual TLS overlay](PRIVATE-HTTPS.md).

For pilot monitoring and capacity measurements, see [pilot operations](PILOT-OPERATIONS.md).

For manual plan assignment and billing, see [pilot subscriptions](SUBSCRIPTIONS.md).
