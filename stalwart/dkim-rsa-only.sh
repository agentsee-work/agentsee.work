#!/usr/bin/env bash
#
# Sign with RSA only: stop Stalwart making and using Ed25519 DKIM keys.
#
#   ./dkim-rsa-only.sh            read only: what is there now
#   ./dkim-rsa-only.sh --apply    change the three domains, delete the Ed25519 keys
#
# Why. December 2026's advisories told everyone to inventory 256-bit elliptic
# curves, Ed25519 among them, without saying what is wrong with them. A DKIM
# public key is published in DNS for anyone to read, and whoever could turn
# that into the private key could sign mail as us and pass DMARC at p=reject.
# The Ed25519 signature bought nothing to weigh against that: Gmail never
# validated it (docs/MAIL-BUILD-RUNBOOK.md) and the RSA one carries alignment.
#
# The order matters, and it is the reverse of publishing:
#
#   1. this script with --apply          the server stops signing with the key
#   2. ./snapshot.sh, then `git diff`    plan.json already says RSA only, so
#                                        the diff should be empty
#   3. tofu apply in infra/              the Ed25519 TXT record leaves DNS
#
# DNS first would do no harm (an Ed25519 signature with no key is a permerror,
# and the RSA signature still aligns), but it leaves mail in flight carrying a
# signature nobody can check.
#
# Not a full `apply` of plan.json, for the reason in README.md: that upserts
# every account with its credentials stripped. This touches three Domain
# objects and deletes signatures by type, read from the server, never by an
# id typed in here.
#
# Credentials from the vault, through op.env beside this file, in one prompt:
#
#   OP_ACCOUNT=agentsee.1password.eu op run --env-file=stalwart/op.env -- ./stalwart/dkim-rsa-only.sh
#
# ⚠ Written 28 December 2026 against CLI v2.0.1's help text and the shapes in
# plan.json, and NOT yet run against the server. The read-only pass prints
# what --apply would act on; read it first.
#
set -euo pipefail
cd "$(dirname "$0")"

URL="${STALWART_URL:-https://mail.agentsee.work}"
USER="${STALWART_USER:-admin@agentsee.work}"
S=(stalwart-cli --url "$URL" --user "$USER")
APPLY=0
[ "${1:-}" = "--apply" ] && APPLY=1

# Without it the CLI asks at the terminal once per call, and a wrong or empty
# answer surfaces as a JSON error three lines later.
if [ -z "${STALWART_PASSWORD:-}" ]; then
  echo "STALWART_PASSWORD is not set. Run this through the vault:" >&2
  echo "  OP_ACCOUNT=agentsee.1password.eu op run --env-file=stalwart/op.env -- ./stalwart/dkim-rsa-only.sh" >&2
  exit 2
fi

# The same picker for both types: the ids of the objects a filter keeps, from
# whatever JSON `query --json` prints (a list, or an object holding one).
pick() {
  python3 -c '
import json, sys
want = sys.argv[1]
data = json.load(sys.stdin)
rows = data if isinstance(data, list) else next(v for v in data.values() if isinstance(v, list))
for r in rows:
    if want == "domains" or r.get("@type") == want:
        print(r["id"])
' "$1"
}

echo "→ domains"
domains=$("${S[@]}" query Domain --json | pick domains)
for id in $domains; do
  "${S[@]}" get Domain "$id" --json | python3 -c '
import json, sys
d = json.load(sys.stdin)
print("  ", d.get("id"), d.get("name"), sorted((d.get("dkimManagement") or {}).get("algorithms") or {}))'
done

echo "→ Ed25519 signatures"
ed=$("${S[@]}" query DkimSignature --json | pick Dkim1Ed25519Sha256)
for id in $ed; do
  "${S[@]}" get DkimSignature "$id" --json | python3 -c '
import json, sys
d = json.load(sys.stdin)
print("  ", d.get("id"), d.get("selector"), d.get("stage"), d.get("domainId"))'
done
[ -n "$ed" ] || echo "   none"

if [ "$APPLY" = 0 ]; then
  echo "read only. --apply sets every domain above to RSA only, then deletes the signatures listed."
  exit 0
fi

echo "→ RSA only on each domain"
for id in $domains; do
  # The whole algorithms object, so that it is replaced whether the server
  # treats a patch as a merge or as a set.
  "${S[@]}" update Domain "$id" --field 'dkimManagement/algorithms={"Dkim1RsaSha256":true}'
  "${S[@]}" get Domain "$id" --json | python3 -c '
import json, sys
d = json.load(sys.stdin)
algs = sorted((d.get("dkimManagement") or {}).get("algorithms") or {})
print("  ", d.get("name"), algs)
sys.exit(0 if algs == ["Dkim1RsaSha256"] else "   not RSA only; nothing deleted")'
done

if [ -n "$ed" ]; then
  echo "→ deleting the Ed25519 signatures"
  "${S[@]}" delete DkimSignature --ids "$(echo $ed | tr ' ' ',')"
fi

echo "→ what is left"
"${S[@]}" query DkimSignature
echo "done. Now ./snapshot.sh and read the diff, then tofu apply in infra/."
