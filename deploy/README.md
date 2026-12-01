# Deployment

## Local production stack

Run from the repository root with Docker Engine and Compose v2:

```sh
node scripts/setup-secrets.mjs
docker compose up --build --wait
node scripts/smoke.mjs http://127.0.0.1:8080
```

The setup script generates separate bootstrap and app-role passwords. On POSIX hosts it uses a private directory so non-root containers can read their individual file mounts without exposing the secret to other host users. On Windows, keep the workspace and secret directories restricted to your account. Secrets are excluded from Docker build contexts and Git. The PostgreSQL bootstrap account creates a separate application role without superuser or role-creation privileges. The app role owns only the StockWise database so Alembic can apply migrations.

The frontend is the only published Compose service. It binds to loopback. The API and database share an internal network. The frontend and API use non-root images at runtime, read-only container root filesystems, writable temporary mounts, and bounded local Docker logs. The backend uses a single worker. The one-shot migration service completes before the API starts. Both the API and frontend check readiness.

## Public demonstration

1. Start a separate writable stack on a trusted host and seed it with `node scripts/demo-data.mjs http://127.0.0.1:8080`. Inspect the dataset name and generated outputs.
2. Set `STOCKWISE_READ_ONLY=true` in the stack's `.env` and run `docker compose up -d --wait`. Verify it with the smoke script.
3. Put an HTTPS reverse proxy in front of the loopback frontend. Serve at the hostname root. Use a rate limit at the public edge appropriate for your traffic and proxy topology.
4. Open the URL from another browser and verify the read-only banner, source confidentiality, and representative analytics and forecast pages.

Public computation routes remain available, including transient scenario previews. Uploads, activation, training, model selection, scenario saving, and original-file downloads require the writable mode. The public profile should contain only data intended for unrestricted viewing. Treat a writable workspace as private and require authentication at the gateway before exposing it.

## Operations

- `GET /api/health/live` checks process liveness. `GET /api/health/ready` checks database tables and artifact storage access. Keep health checks private if deploying through a managed gateway.
- Log output is available through `docker compose logs --tail=150 api`. Error responses carry a request ID. Avoid placing private identifiers, credentials, or tokens in query strings.
- The `postgres_data` volume stores PostgreSQL data. The `artifact_data` volume stores raw, normalized, and model files. Back them up as a coordinated pair during a maintenance window with writes suspended. A successful restore must include both.
- The PostgreSQL init script runs when the database volume is first initialized. Changing a secret file later requires updating the corresponding database role password and restarting the dependent services.
- Rebuild and rerun smoke and advisory checks when changing application dependencies or upstream base images.

The verification host had no Docker daemon. Compose configuration was validated, and the runtime checks that require Docker are listed in [release verification](../docs/RELEASE.md).
