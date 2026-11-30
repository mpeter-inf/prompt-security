#!/usr/bin/env bash
# Verifies certificate, chain, key match and (optionally) the running TLS endpoint.
#   ./pki/scripts/04-verify.sh pki/issued/demo.crt [pki/private/demo.key] [demo.worklabs-acme.de:443]
set -euo pipefail
cd "$(dirname "$0")/.."
CRT="$OLDPWD/${1:?specify the certificate}"; KEY="${2:-}"; ENDPOINT="${3:-}"
[[ "$1" = /* ]] && CRT="$1"
openssl verify -CAfile root/root-ca.crt "$CRT"
openssl x509 -in "$CRT" -noout -subject -issuer -dates -ext subjectAltName,extendedKeyUsage,basicConstraints
if [[ -n "$KEY" ]]; then
  [[ "$KEY" = /* ]] || KEY="$OLDPWD/$KEY"
  a=$(openssl x509 -in "$CRT" -noout -pubkey | openssl sha256)
  b=$(openssl pkey -in "$KEY" -pubout | openssl sha256)
  [[ "$a" == "$b" ]] && echo "Key matches the certificate." || { echo "Key does NOT match the certificate!" >&2; exit 1; }
fi
if [[ -n "$ENDPOINT" ]]; then
  echo | openssl s_client -connect "$ENDPOINT" -servername "${ENDPOINT%%:*}" -CAfile root/root-ca.crt 2>/dev/null \
    | grep -E "Verify return code|subject=|issuer="
fi
