#!/usr/bin/env bash
# Creates the self-signed root CA (RSA 4096, SHA-256, 10 years).
# The private key is AES-256 encrypted. After signing the server certificates, back up
# pki/root/root-ca.key offline (e.g. encrypted USB stick) and remove it from the host.
#
#   ./pki/scripts/01-init-root-ca.sh
#   ROOT_CA_NOPASS=1 ...   # ONLY for throwaway test environments
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
mkdir -p root issued csr

DAYS="${ROOT_CA_DAYS:-3650}"
if [[ -f root/root-ca.key ]]; then
  echo "root/root-ca.key already exists – aborting (no overwrite)." >&2
  exit 1
fi

if [[ "${ROOT_CA_NOPASS:-0}" == "1" ]]; then
  echo "WARNING: root CA key is created UNENCRYPTED (test only)." >&2
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -out root/root-ca.key
else
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -aes-256-cbc -out root/root-ca.key
fi

openssl req -new -x509 -config openssl/root-ca.cnf -key root/root-ca.key \
  -days "$DAYS" -sha256 -out root/root-ca.crt
chmod 644 root/root-ca.crt

echo
openssl x509 -in root/root-ca.crt -noout -subject -issuer -dates -fingerprint -sha256
echo
echo "Root certificate: pki/root/root-ca.crt  → distribute to the Windows jump host and Ubuntu"
echo "Root key:         pki/root/root-ca.key  → back up offline, then delete from the host"
