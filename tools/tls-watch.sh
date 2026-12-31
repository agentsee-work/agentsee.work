#!/usr/bin/env bash
#
# What our public hosts answer with, checked against the dates that matter.
#
#   ./tools/tls-watch.sh            every check; exit 1 if any failed
#   TODAY=2027-01-20 ./tools/tls-watch.sh    as it will read on another day
#
# Written after December 2026's advisories on 256-bit elliptic curves (AGE-163).
# Browsers are reported to reject a certificate chain holding a P-256 CA key
# from 15 March 2027 (Windows from 23 February), and Cloudflare, whose chain
# ours is, to have reissued by 15 January. None of that is ours to do, which is
# exactly why something has to look: the first we would otherwise hear of it is
# a visitor's browser refusing the site.
#
# Four things, per host:
#
#   chain    no certificate above the leaf has a P-256 key. A warning until
#            P256_CA_FAILS_FROM, a failure from then. The root is not sent in
#            a handshake, so this sees the intermediates only.
#   leaf     reported, and never a failure: a P-256 leaf is not what browsers
#            reject, and Stalwart's ACME client can make nothing else yet.
#   expiry   the leaf has more than EXPIRY_DAYS left. Renewal is automatic on
#            both sides; this is what notices when it has stopped.
#   hybrid   the host accepts the post-quantum hybrid key exchange
#            X25519MLKEM768. All of ours did on 28 December 2026, so a miss is
#            a regression. Skipped when the local OpenSSL has no ML-KEM.
#
# And for mail: every DKIM selector in infra/terraform.tfvars is published
# (a missing one breaks alignment the day the relay changes), with a warning
# for any Ed25519 key still in DNS.
#
# And for the relay our mail leaves through (SMTP2GO, not ours): whether it
# accepts the hybrid key exchange is compared with RELAY_HYBRID, what it did
# when last looked at. On 31 December 2026 it did not, on any port or address,
# and nobody there has said when it will. So a difference is a failure in
# either direction: the day it starts is news worth a red run (set
# RELAY_HYBRID=yes below, and from then a miss is a regression like our own).
# A relay that does not answer at all is skipped: its being up is not this
# script's business.
#
# Needs openssl and dig. Port 25 is skipped where the network refuses it
# (GitHub's runners do), since 465 and 993 show the same certificate.
#
set -uo pipefail

TODAY="${TODAY:-$(date -u +%F)}"
P256_CA_FAILS_FROM="${P256_CA_FAILS_FROM:-2027-01-16}"
EXPIRY_DAYS="${EXPIRY_DAYS:-14}"
DOMAIN="${DOMAIN:-agentsee.work}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"

WEB=("$DOMAIN" "www.$DOMAIN" "engine.$DOMAIN" "see.$DOMAIN" "media.$DOMAIN" "mta-sts.$DOMAIN")
MAIL="mail.$DOMAIN"
# The relay host and port in stalwart/plan.json.
RELAY="${RELAY:-mail.smtp2go.com:8465}"
RELAY_HYBRID="${RELAY_HYBRID:-no}"

fails=0
warns=0
fail() { fails=$((fails + 1)); echo "  FAIL  $*"; [ -n "${GITHUB_ACTIONS:-}" ] && echo "::error::$*"; return 0; }
warn() { warns=$((warns + 1)); echo "  warn  $*"; [ -n "${GITHUB_ACTIONS:-}" ] && echo "::warning::$*"; return 0; }
ok()   { echo "  ok    $*"; }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

hybrid_here=0
openssl list -kem-algorithms 2>/dev/null | grep -qi 'mlkem768' && hybrid_here=1

# connect <host> <port> [starttls-protocol] [extra s_client arguments…]
connect() {
  local host="$1" port="$2" starttls="${3:-}"
  shift 3 2>/dev/null || shift $#
  local args=(-connect "$host:$port" -servername "$host")
  [ -n "$starttls" ] && args+=(-starttls "$starttls")
  # Held open a moment: an SMTP server that is still greeting when stdin
  # closes drops the handshake.
  (sleep 3) | timeout 25 openssl s_client "${args[@]}" "$@" 2>/dev/null
}

# The curve or size of a certificate's key: "prime256v1", "secp384r1", "rsa 2048".
key_of() {
  local text
  text="$(openssl x509 -in "$1" -noout -text 2>/dev/null)"
  if grep -q 'ASN1 OID' <<<"$text"; then
    sed -n 's/.*ASN1 OID: *//p' <<<"$text" | head -1
  else
    echo "rsa $(sed -n 's/.*Public-Key: (\([0-9]*\) bit).*/\1/p' <<<"$text" | head -1)"
  fi
}

check() {
  local host="$1" port="$2" starttls="${3:-}" label="$1:$2"
  echo "$label"
  local dir="$tmp/$host-$port"
  mkdir -p "$dir"
  connect "$host" "$port" "$starttls" -showcerts >"$dir/out"
  awk -v d="$dir" '/BEGIN CERTIFICATE/{n++} n{print > (d "/cert" n ".pem")}' "$dir/out"
  if [ ! -s "$dir/cert1.pem" ]; then
    if [ "$port" = 25 ]; then echo "  skip  no answer on port 25 from this network"; return; fi
    fail "$label gave no certificate"
    return
  fi

  local n=0 f key
  for f in "$dir"/cert*.pem; do
    n=$((n + 1))
    key="$(key_of "$f")"
    local subject
    subject="$(openssl x509 -in "$f" -noout -subject 2>/dev/null | sed 's/^subject=//')"
    if [ "$n" = 1 ]; then
      ok "leaf key $key ($subject)"
      if ! openssl x509 -in "$f" -noout -checkend $((EXPIRY_DAYS * 86400)) >/dev/null; then
        fail "$label certificate expires within $EXPIRY_DAYS days: $(openssl x509 -in "$f" -noout -enddate | sed 's/notAfter=//')"
      fi
    elif [ "$key" = prime256v1 ]; then
      if [[ "$TODAY" < "$P256_CA_FAILS_FROM" ]]; then
        warn "$label chain has a P-256 CA key ($subject); browsers reject it from 15 March 2027"
      else
        fail "$label chain still has a P-256 CA key ($subject); browsers reject it from 15 March 2027"
      fi
    else
      ok "CA key $key ($subject)"
    fi
  done

  if [ "$hybrid_here" = 1 ]; then
    if connect "$host" "$port" "$starttls" -groups X25519MLKEM768 | grep -q 'Negotiated TLS1.3 group: X25519MLKEM768'; then
      ok "hybrid key exchange"
    else
      fail "$label no longer accepts the hybrid key exchange X25519MLKEM768"
    fi
  fi
}

echo "as of $TODAY; a P-256 CA key fails from $P256_CA_FAILS_FROM; openssl $(openssl version | cut -d' ' -f2)"
[ "$hybrid_here" = 1 ] || echo "this OpenSSL has no ML-KEM: the hybrid check is skipped"

for h in "${WEB[@]}"; do check "$h" 443; done
check "$MAIL" 443
check "$MAIL" 465
check "$MAIL" 993
check "$MAIL" 25 smtp

echo "relay ${RELAY}"
relay_host="${RELAY%:*}"
relay_port="${RELAY##*:}"
if [ "$hybrid_here" != 1 ]; then
  echo "  skip  this OpenSSL has no ML-KEM"
elif ! connect "$relay_host" "$relay_port" "" | grep -q 'BEGIN CERTIFICATE'; then
  echo "  skip  no answer from the relay"
else
  relay_now=no
  connect "$relay_host" "$relay_port" "" -groups X25519MLKEM768 | grep -q 'Negotiated TLS1.3 group: X25519MLKEM768' && relay_now=yes
  if [ "$relay_now" = "$RELAY_HYBRID" ]; then
    ok "hybrid key exchange: $relay_now, as expected"
  elif [ "$relay_now" = yes ]; then
    fail "the relay $RELAY now accepts the hybrid key exchange X25519MLKEM768: set RELAY_HYBRID=yes in tools/tls-watch.sh and note it on AGE-163"
  else
    fail "the relay $RELAY no longer accepts the hybrid key exchange X25519MLKEM768"
  fi
fi

echo "DKIM"
# The selectors between `dkim_records = {` and its closing brace.
selectors="$(awk '/^dkim_records *= *\{/{on=1; next} on && /^\}/{on=0} on' "$HERE/infra/terraform.tfvars" | sed -n 's/^ *"\([^"]*\)".*/\1/p')"
[ -n "$selectors" ] || fail "no DKIM selectors read from infra/terraform.tfvars"
for s in $selectors; do
  txt="$(dig +short TXT "$s._domainkey.$DOMAIN" | tr -d '" ')"
  if [ -z "$txt" ]; then
    fail "DKIM selector $s is in infra/terraform.tfvars and not in DNS"
  elif grep -q 'k=ed25519' <<<"$txt"; then
    warn "DKIM selector $s is an Ed25519 key, still published"
  else
    ok "$s published ($(sed -n 's/.*k=\([a-z0-9]*\).*/\1/p' <<<"$txt"))"
  fi
done

echo
echo "$fails failed, $warns warned"
[ "$fails" = 0 ]
