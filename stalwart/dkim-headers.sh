#!/usr/bin/env bash
#
# Every DKIM signature signs From, Subject and To, and nothing else.
#
#   ./dkim-headers.sh            read only: what each signature signs now
#   ./dkim-headers.sh --apply    set the ones that differ
#
# Why. Stalwart's default set is Subject:To:From:Date:Message-ID, and SMTP2GO
# rewrites Message-Id and regenerates Date after we have signed, so a
# signature over either breaks in transit (docs/MAIL-BUILD-RUNBOOK.md, found
# September 2026). agentsee.work was set to From:Subject:To then. The keys of
# test.agentsee.work and mail.agentsee.work were made later with the default
# and never corrected, which nobody saw because neither sends relayed mail;
# the day one does, its own signature would fail and only the relay's would
# carry DMARC.
#
# Like dkim-rsa-only.sh: a few objects changed by id read from the server,
# never a full `apply` of plan.json, and the same way of running it:
#
#   OP_ACCOUNT=agentsee.1password.eu op run --env-file=stalwart/op.env -- ./stalwart/dkim-headers.sh
#
# Then ./snapshot.sh, and compare with plan.json as parsed JSON.
#
# Run against the server on 28 December 2026: two signatures changed, and the
# snapshot afterwards matched the plan with no difference.
#
set -euo pipefail
cd "$(dirname "$0")"

URL="${STALWART_URL:-https://mail.agentsee.work}"
USER="${STALWART_USER:-admin@agentsee.work}"
S=(stalwart-cli --url "$URL" --user "$USER")
APPLY=0
[ "${1:-}" = "--apply" ] && APPLY=1
WANT="From,Subject,To"

if [ -z "${STALWART_PASSWORD:-}" ]; then
  echo "STALWART_PASSWORD is not set. Run this through the vault:" >&2
  echo "  OP_ACCOUNT=agentsee.1password.eu op run --env-file=stalwart/op.env -- ./stalwart/dkim-headers.sh" >&2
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

HEADERS='",".join(sorted(k for k, v in (d.get("headers") or {}).items() if v))'

echo "→ signatures"
sigs=$(ids DkimSignature)
[ -n "$sigs" ] || { echo "no signatures came back" >&2; exit 1; }
change=""
for id in $sigs; do
  got="$(field DkimSignature "$id" "$HEADERS")"
  mark="ok    "
  [ "$got" = "$WANT" ] || { mark="change"; change="$change $id"; }
  echo "   $mark $id $(field DkimSignature "$id" 'd.get("selector")') [$got]"
done
change="${change# }"

if [ -z "$change" ]; then
  echo "every signature signs $WANT already."
  exit 0
fi
if [ "$APPLY" = 0 ]; then
  echo "read only. --apply sets the ones marked change to $WANT."
  exit 0
fi

echo "→ setting $WANT"
for id in $change; do
  # The whole object, so that it is replaced and not merged into.
  "${S[@]}" update DkimSignature "$id" --field 'headers={"From":true,"Subject":true,"To":true}'
  got="$(field DkimSignature "$id" "$HEADERS")"
  echo "   $id [$got]"
  [ "$got" = "$WANT" ] || { echo "   not $WANT; stopping" >&2; exit 1; }
done
echo "done. Now ./snapshot.sh and compare with plan.json."
