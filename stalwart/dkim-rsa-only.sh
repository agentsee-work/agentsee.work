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

# What the CLI prints with --json is not one shape: `query` gives one object a
# line (found the hard way, 28 December 2026), `get` gives one object. So read
# either, or a list, and say what arrived when it is none of them.
READ='
import json, sys
def rows(text):
    try:
        data = json.loads(text)
        if isinstance(data, list): return data
        if isinstance(data, dict):
            inner = [v for v in data.values() if isinstance(v, list)]
            return inner[0] if len(inner) == 1 and len(data) <= 3 and "id" not in data else [data]
    except ValueError:
        pass
    out = []
    for line in text.splitlines():
        if line.strip():
            try: out.append(json.loads(line))
            except ValueError: sys.exit("not JSON from the CLI:\n" + text[:400])
    return out
text = sys.stdin.read()
got = rows(text)
'

# ids <Type>: every id of that type on the server.
ids() {
  "${S[@]}" query "$1" --json | python3 -c "$READ"'
for r in got:
    i = r if isinstance(r, str) else r.get("id")
    if not i: sys.exit("a row with no id:\n" + text[:400])
    print(i)'
}

# field <Type> <id> <python expression over d>: one object, one value printed.
field() {
  "${S[@]}" get "$1" "$2" --json | python3 -c "$READ"'
if len(got) != 1: sys.exit("expected one object:\n" + text[:400])
d = got[0]
print(eval(sys.argv[1]))' "$3"
}

ALGS='",".join(sorted((d.get("dkimManagement") or {}).get("algorithms") or {}))'

echo "→ domains"
domains=$(ids Domain)
[ -n "$domains" ] || { echo "no domains came back" >&2; exit 1; }
for id in $domains; do
  echo "   $id $(field Domain "$id" 'd.get("name")') [$(field Domain "$id" "$ALGS")]"
done

echo "→ Ed25519 signatures"
ed=""
sigs=$(ids DkimSignature)
for id in $sigs; do
  # By the type the server reports for the object itself, never by its name.
  if [ "$(field DkimSignature "$id" 'd.get("@type")')" = Dkim1Ed25519Sha256 ]; then
    ed="$ed $id"
    echo "   $id $(field DkimSignature "$id" '" ".join(str(d.get(k)) for k in ("selector", "stage", "domainId"))')"
  fi
done
ed="${ed# }"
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
  got="$(field Domain "$id" "$ALGS")"
  echo "   $id [$got]"
  [ "$got" = Dkim1RsaSha256 ] || { echo "   not RSA only; nothing deleted" >&2; exit 1; }
done

if [ -n "$ed" ]; then
  echo "→ deleting the Ed25519 signatures"
  "${S[@]}" delete DkimSignature --ids "$(echo $ed | tr ' ' ',')"
fi

echo "→ what is left"
"${S[@]}" query DkimSignature
echo "done. Now ./snapshot.sh and read the diff, then tofu apply in infra/."
