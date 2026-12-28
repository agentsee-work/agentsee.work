# COMMITTED, deliberately. Read infra/.gitignore for why.
#
# Nothing here is secret: an SSH *public* key, DKIM *public* keys, DNS records
# that are world-readable anyway, and two flags. Every credential comes from
# op.env via `op run`.
#
# ⚠ If you are tempted to put a secret here, put it in 1Password and reference
# it from op.env instead. The moment this file holds a secret it has to be
# ignored again, and then plans differ by machine — which is how a second laptop
# ends up offering to destroy the apex MX.

ssh_public_key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAILnznjfRNwGZEae/CicL166E5Ilcs/SObqOKNrs7R/+8 agentsee-mail"

# Matches the DMARC record already live in the zone, so importing it below
# produces a zero diff. Drops to "none" at phase 3, before sending starts.
dmarc_policy = "reject"

# From SMTP2GO's Sender Domains screen. Labels are relative to the domain.
#   em989721            return-path (VERP) — this is what makes SPF pass
#   s989721._domainkey  their DKIM key, delegated to their DNS
#   link                tracking. Published for verification; tracking is OFF
smtp2go_cname_records = {
  "em989721"           = "return.smtp2go.net"
  "s989721._domainkey" = "dkim.smtp2go.net"
  "link"               = "track.smtp2go.net"
}

# Stalwart's own DKIM public keys, read from the WebAdmin 11 September 2026.
# Public halves only — the private keys live on the box and in the backups.
# RSA only since 28 December 2026: the Ed25519 key was withdrawn (see
# stalwart/dkim-rsa-only.sh for why, and for the order to do it in).
dkim_records = {
  "v1-rsa-20260911"     = "v=DKIM1; k=rsa; p=MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA1J2+1+nwOpZiDgdA+LbrhR58tFljrB2cYFrtyQiOfYFQlTAFMn2/bjO2IKDW5HY2C8tbthi4UVtQckktu61/kxtcojYMAIkLfM0K9z+nlCw8EenQIfcoG7k5B1qTK2sG50aRZq242I3Hy6F7cU4TWZ0JDuEjvDGU+qK+EvpmIaJNNmZXMJNsIzWHhjgfd84hDcHWA3j6a+wPRoqocl9QRvaN9dpA/iJ+pUm1Sy7VP9rMJnNiOwDbiwpwXqVMQBBCyupMNArq/XFDiJ8BNtUbgovB6FJesey7rtFaKq8YsiDRW4154gRE8tZamiR1p8l1qAdx0xp751SpeZdLTrwIBwIDAQAB"
}

# ⚠ THE CUTOVER — 14 September 2026. Apex MX moves to our own server.
enable_apex_mx = true

# Let's Encrypt account, from the AcmeProvider's accounturi. Public by design —
# it goes into the CAA record so only our account can issue for this domain.
acme_account_id = "3736679926"

# ⚠ Both empty until mta-sts.agentsee.work and ua-auto-config.agentsee.work are
# in the certificate's SANs. Publishing an MTA-STS policy on a hostname without
# a valid certificate makes senders REFUSE to deliver rather than fall back —
# strictly worse than not publishing at all.
#
# Enabled 16 September 2026, once the certificate covered both policy hosts and
# https://mta-sts.agentsee.work/.well-known/mta-sts.txt served in `testing` mode.
#
# ⚠ Bump mta_sts_id whenever the POLICY changes, or senders keep enforcing the
# cached one. Take both values from `stalwart-cli get Domain b`.
mta_sts_id          = "4410731174407226804"
ua_auto_config_hash = "jvR8LcNlYIuK3QEJm8c2IMoEUNoKwhQYUs2uCq55j+E="

bluesky_did = "did:plc:6247kupcnwvc4lu5vmbf4fni"

# Search Console, Domain property for agentsee.work, 12 November 2026.
google_site_verification = "g8U7jzT-meh8epQPXA6UtCv39iH9LxneJpm0TgUjHrM"

# Bing Webmaster Tools, verified in its own right, 12 November 2026.
bing_site_verification = "5454c0caf402dd9253b77d4be4ea082a"

# The podcast engine's tunnel (podcast/engine.tf), applied 16 October 2026.
# An identifier: the CNAME dns.tf makes from it is public anyway.
engine_tunnel_id = "05a5debb-5f1a-412d-9eb9-3866d5f5be59"
