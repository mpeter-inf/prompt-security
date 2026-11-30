#!/usr/bin/env bash
# Signs a server CSR with the root CA.
#  * verifies the CSR signature
#  * shows subject + SANs for approval
#  * enforces the server profile (CA:FALSE, serverAuth) regardless of the CSR content
#
#   ./pki/scripts/03-sign-csr.sh pki/csr/demo.csr [days=365]
set -euo pipefail
cd "$(dirname "$0")/.."
CSR_IN="${1:?specify the CSR file}"
DAYS="${2:-365}"
[[ "$CSR_IN" = /* ]] || CSR_IN="$OLDPWD/$CSR_IN"
[[ -f "$CSR_IN" ]] || { echo "CSR not found: $CSR_IN" >&2; exit 1; }
[[ -f root/root-ca.key ]] || { echo "root/root-ca.key missing (root CA offline? provide it temporarily)" >&2; exit 1; }

NAME="$(basename "$CSR_IN" .csr)"
mkdir -p issued

openssl req -in "$CSR_IN" -noout -verify
echo "---------------------------------------------------------------"
openssl req -in "$CSR_IN" -noout -subject
SAN="$(openssl req -in "$CSR_IN" -noout -text | grep -A1 "Subject Alternative Name" | tail -1 | sed "s/^ *//")"
[[ -n "$SAN" ]] || { echo "CSR without SAN – rejected." >&2; exit 1; }
echo "SAN: $SAN"
echo "Validity: $DAYS days, profile: serverAuth"
echo "---------------------------------------------------------------"
if [[ "${SIGN_YES:-0}" != "1" ]]; then
  read -r -p "Issue certificate? [y/N] " ok
  [[ "$ok" =~ ^[yY]$ ]] || { echo "Aborted."; exit 1; }
fi

openssl x509 -req -in "$CSR_IN" -CA root/root-ca.crt -CAkey root/root-ca.key \
  -CAcreateserial -CAserial root/root-ca.srl -days "$DAYS" -sha256 \
  -copy_extensions copy -extfile openssl/server-ext.cnf -extensions server_cert \
  -out "issued/$NAME.crt"
chmod 644 "issued/$NAME.crt"

openssl verify -CAfile root/root-ca.crt "issued/$NAME.crt"
echo "Certificate: pki/issued/$NAME.crt"
