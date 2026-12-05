# Production security controls

Serve StockWise from its configured HTTPS origin through a gateway you operate. The gateway authenticates users and strips client-supplied assertions before signing the login request. Keep the API and PostgreSQL on private networks. The Compose API ignores forwarded identity and proxy headers. The browser uses same-origin requests, and the API rejects foreign Origin values without enabling CORS. Keep browser and API caching disabled for session and business responses.

## Limits

The supported deployment uses one API worker. Token buckets are local to that process. The defaults allow 900 requests per minute before authentication, 120 authentication requests per minute and 300 requests per minute per served workspace. Up to four state-changing requests may run concurrently per workspace. Health probes use a separate path. The edge proxy also limits API request bursts. Rate-limited responses include Retry-After. With multiple API processes, use shared rate limiting at the gateway before scaling.

Each workspace has a database-serialized quota of 250 retained dataset versions and 2 GiB of original CSVs by default. A rejected upload or remap leaves prior datasets intact. Configure limits with STOCKWISE_LIMIT_EDGE_PER_MINUTE, STOCKWISE_LIMIT_AUTH_PER_MINUTE, STOCKWISE_LIMIT_TENANT_PER_MINUTE, STOCKWISE_LIMIT_CONCURRENT_WRITES, STOCKWISE_LIMIT_DATASET_BYTES and STOCKWISE_LIMIT_DATASET_VERSIONS. Model training retains its separate concurrency guard. Size artifact volumes for normalized datasets, models and other derived files because those do not count toward the original-CSV quota.

Uploads require uncompressed UTF-8 CSV. Server-generated identifiers determine artifact paths. Linked or nonregular artifacts are rejected. Protect the artifact volume from other writers. Keep the migration owner credential out of the API service. See [workspace isolation](TENANCY.md).

## Credential rotation and logging

Pause gateway sign-ins during a coordinated signing-key change. Generate a fresh random key, update the restricted key file and the gateway signer, then restart all API workers and resume sign-ins. Verify the retired key and pre-rotation sessions fail. Previously consumed assertion IDs remain recorded until expiration. This is a hard cutover, so users sign in again.

The proxy access log records status and request IDs without URLs or query strings. StockWise emits bounded security events with request IDs, tenant IDs when known and keyed principal pseudonyms. The workspace audit remains available to authorized Owners. Restrict log access and retention. Never place credentials, cookies, signed assertions or invitation codes in URLs or logs.

Phase 7.5 checked npm and 39 installed Python packages against public advisory data. Neither scan reported matches. Phase 7.5A used Trivy to scan freshly built images. See the [container verification and remaining findings](CONTAINER-SECURITY.md).
