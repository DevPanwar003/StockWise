# Workspace authentication

Deploy behind an HTTPS gateway you operate. The gateway must authenticate users, enforce membership in this single workspace and strip all client-supplied X-StockWise-Assertion headers. On authenticated POST /api/auth/login only, it must inject one freshly signed assertion. Route the browser and API through the same public origin. Preserve Origin, Cookie, and Set-Cookie end to end. Keep the gateway's upstream and PostgreSQL private. Protect sign-in at the gateway with rate limits and exclude assertion and cookie headers from logs.

## Gateway signing contract

Send a compact JWT with header {"alg":"HS256","typ":"JWT"}. Its claims are:

- iss and aud exactly match the configured issuer and audience.
- sub is the stable upstream member identifier.
- iat and exp are integer UTC Unix seconds. Lifetime is at most 120 seconds. Optional nbf is checked.
- jti is a fresh, unpredictable base64url identifier of 16–128 characters. The application rejects reuse.

Provision the gateway and API with the same random secret of at least 32 bytes. The API expects its unpadded base64url representation in STOCKWISE_GATEWAY_KEY_FILE. Compose mounts the file specified by STOCKWISE_GATEWAY_SECRET_FILE. Set STOCKWISE_GATEWAY_ISSUER, STOCKWISE_GATEWAY_AUDIENCE and STOCKWISE_GATEWAY_ORIGIN. The origin must be canonical HTTPS without a trailing slash or path. Use a restricted secret file excluded from source control.

## Session enforcement

After gateway sign-in, the StockWise sign-in button exchanges the assertion for an eight-hour opaque session. PostgreSQL or SQLite stores only the session token digest. The cookie is host-only, Secure, HttpOnly and SameSite Strict. Write requests also require the exact configured Origin. Every protected request checks expiration and revocation. Application logout revokes the cookie server-side. Gateway sign-out and immediate revocation on upstream membership changes require gateway-side enforcement on subsequent requests. Coordinated signing-key rotation invalidates existing application sessions.

Sign-in also requires an enabled, operator-provisioned [workspace membership](TENANCY.md).

The only public API reads are health, capabilities and session status. A missing gateway configuration fails closed. Alembic revisions 0017 and 0018 add sessions and workspace isolation. Verify on a disposable database before deployment. The test preview is the only unauthenticated mode and is restricted to temporary synthetic SQLite storage and loopback. API permissions follow [workspace roles](ACCESS-CONTROL.md). See [production controls](SECURITY.md) for rate limits, request logging and key rotation.
