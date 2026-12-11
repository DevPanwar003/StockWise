# Private StockWise HTTPS deployment

This overlay is intended for an operator-managed private workspace. A self-hosted X.509 CA supplies client identities and Nginx authenticates them with mutual TLS. There is no external account service. Certificate provisioning is manual and needs a managed client fleet. Browser self-service and OIDC integration remain outside this deployment.

## Configuration

Use Docker Compose 2.24.4 or later for the port reset in the overlay. Start from the PostgreSQL-only [Compose deployment](README.md). Supply the existing PostgreSQL and assertion secrets and set a unique issuer, audience and canonical HTTPS origin. Set these paths to operator-managed files accessible to the non-root ingress container, with restrictive host ACLs.

| Setting | Value |
| --- | --- |
| STOCKWISE_TLS_CHAIN and STOCKWISE_TLS_KEY | HTTPS server certificate chain and matching private key |
| STOCKWISE_CLIENT_CA and STOCKWISE_CLIENT_CRL | Dedicated client CA certificate chain and a current CRL in PEM |
| STOCKWISE_HTTPS_PORT | Loopback host port, 8443 by default |
| STOCKWISE_GATEWAY_ISSUER and STOCKWISE_GATEWAY_AUDIENCE | Stable gateway identity shared by signer, API and enrolled memberships |
| STOCKWISE_GATEWAY_ORIGIN | Exact browser HTTPS origin including the port when applicable |

Issue unique client-auth leaf certificates from a dedicated CA. Never mount the CA private key. Set the membership subject to the lowercase SHA-256 of the DER leaf certificate. Renewals have a different fingerprint and require explicit enrollment. Keep the leaf private key under the customer's or operator's control. Install the issuing CA for server trust only where appropriate and use the configured HTTPS host in the browser.

```sh
docker compose -f compose.yaml -f compose.mtls.yaml config --quiet
docker compose -f compose.yaml -f compose.mtls.yaml up -d --build --wait
```

Ingress is the sole published service. The signer runs on a dedicated internal network with no host port. Nginx verifies the client certificate and CRL and replaces all client-supplied assertion and certificate headers. The signer has no database access. The API verifies the signature and binds the certificate subject to the application session on protected requests. Restrict Docker control to operators with access equivalent to the host administrator. Keep the deployment on loopback until target environment approval.

## Offboarding, rotation and monitoring

Disable the StockWise membership first to invalidate existing application sessions. Revoke the client certificate, issue an updated CRL and recreate ingress to close existing TLS connections. Verify that both the old certificate and app session are rejected. Logout revokes the app session. The client certificate remains available until removed or revoked.

Rotate the assertion key with ingress offline. Replace the secret for both signer and API, recreate both services and then restore ingress. Verify that prior sessions fail and fresh sign-in succeeds. For rollback, restore the known-good image and configuration with a valid CRL, then issue a fresh coordinated assertion key. Keep ingress offline when an identity or database migration fails. Recover into a disposable destination first before promoting any backup.

Check migration exit status, restricted API readiness and ingress HTTPS using a dedicated private probe identity. Keep monitoring credentials out of URLs and logs. The proxy logs method, status, timing, body byte count and request ID. It excludes assertion, cookie, certificate, path and query values.

## Backup and recovery gate

Follow [recovery](RECOVERY.md) for sealed archives and AES-256-GCM encryption. Place PostgreSQL, artifact volumes and any plaintext staging on encryption-backed storage with independently recoverable keys. Keep offline recovery copies of the encryption key and manifest signing key separate from the host and backup archive. Test restoration after denying access to the primary keys. Rotate archive keys per retention policy and retain prior keys until protected archives expire. Test the host encryption mapping and recovery procedure in the actual target environment. The application archive test alone does not establish that storage control.

## Disposable verification

The Docker rehearsal used a temporary private CA, two client certificates and a freshly migrated PostgreSQL database. The verified owner could sign in. The unregistered certificate could not sign in or use the owner's cookie. Requests without certificates, cross-origin sign-in, forged headers and attempts to switch to an unserved workspace were rejected or ignored as appropriate. Session expiry, logout, membership offboarding and coordinated assertion-key rotation passed. PostgreSQL readiness used the restricted runtime role. No internal service published a host port, and seeded header and cookie values were absent from logs.

The disposable backup drill replaced the primary archive key and recovered identical bytes with the retained recovery copy. The copy was held locally for the test. Host disk encryption, genuinely offline escrow, CRL replacement against a revoked leaf and activation of a second production workspace remain unverified.
