# Private pilot identity and recovery procedures

Customer access requires approval after the target checks pass.

## Private DNS and TLS

1. Reserve an organization-controlled hostname on private DNS. For the existing loopback-only ingress, use an authorized operator tunnel or approved private transport. Test from an enrolled network and confirm the name and service are unreachable from an unauthorized network. Keep PostgreSQL, API and signer internal.
2. Issue the server leaf for the exact hostname in the SAN. Configure the chain and private key as file secrets. Match the browser HTTPS origin, including any nondefault port, to STOCKWISE_GATEWAY_ORIGIN. Set a stable issuer and audience. Run the [private-pilot deployment checks](../docs/PRIVATE-PILOT-INFRASTRUCTURE.md).
3. Issue per-user client-auth leaves from the dedicated client CA after confirming the identity and obtaining approval. Keep the CA signing key offline. Keep each leaf private key on its managed endpoint. Calculate the lowercase SHA-256 DER fingerprint and use it as the membership subject under the configured issuer. Assign the least-privilege role in the approved workspace. Record the leaf serial, fingerprint, owner and expiry in the restricted enrollment log.

   ```sh
   openssl x509 -in approved-client.pem -outform DER | openssl dgst -sha256
   openssl verify -purpose sslclient -CAfile client-ca.pem -CRLfile client.crl -crl_check approved-client.pem
   ```

4. Test normal sign-in with the approved leaf, rejection of an unregistered leaf, denial without a certificate, and inability to switch to an unauthorized workspace. Test a certificate renewal by enrolling the replacement fingerprint and offboarding the old leaf.

## Offboarding

1. An authorized workspace operator disables the membership immediately. Verify its existing authenticated cookie is denied. Preserve audit attribution.
2. The CA custodian revokes the identified client serial and signs a fresh CRL. Verify the CRL's issuer and validity dates. Deploy it via the existing ingress secret path and recreate ingress using the same pinned images so existing TLS connections close. Keep the currently valid CRL during rollback.
3. Test the old leaf with its existing cookie, a new connection using the revoked leaf and a separate authorized client. The first two must fail and the authorized client must still pass. Record the revocation time, audit reference and CRL identifier. If CRL publication or verification fails, keep the private ingress closed.

## Encrypted storage and independent recovery

1. On the designated host, an authorized operator maps the actual PostgreSQL volume, artifact volume, backup store and plaintext staging directory to their underlying devices. Record the mount mapping and affirmative encryption evidence for each. On Linux with LUKS, correlate `findmnt` and `lsblk` with `cryptsetup status`. On Windows, use an authorized BitLocker status check. Confirm swap or scratch storage cannot leak plaintext.
2. Give the archive encryption and manifest-signing recovery copies to an independent custodian. Keep those keys apart from the archive, gateway secret and primary backup host. Record key identifiers without recording key material.
3. Make primary keys unavailable during an observed restore. The second custodian supplies an independently held offline copy through an approved channel. Authenticate the archive and restore the paired database and artifacts to fresh encrypted destinations. Verify tenant scope, ledger, model artifacts, reports and fresh export evidence. Record dual sign-off, measured recovery time and the verified snapshot boundary.
4. Keep access closed if storage encryption, independent custody, or restore cannot be verified. Use the [recovery runbook](RECOVERY.md) for the operational commands.
