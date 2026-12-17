#!/usr/bin/env bash
# Creates private key + CSR ON THE TARGET SYSTEM. The key never leaves the system,
# only the CSR is handed to the root CA.
#
#   ./pki/scripts/02-create-key-csr.sh <name> <dns1> [dns2 ...] [--ip 10.50.50.10]
#   Example (Ubuntu Docker host, all demo subdomains as SAN):
#   ./pki/scripts/02-create-key-csr.sh demo demo.worklabs-acme.de portal.worklabs-acme.de chat.worklabs-acme.de \
#       homegrown.worklabs-acme.de agentic.worklabs-acme.de oss-agent.worklabs-acme.de code.worklabs-acme.de git.worklabs-acme.de mcp.worklabs-acme.de \
#       employees.worklabs-acme.de redteam.worklabs-acme.de llm.worklabs-acme.de webui.worklabs-acme.de --ip 10.50.50.10
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $# -ge 2 ]] || { sed -n '2,10p' "$0"; exit 1; }

NAME="$1"; shift
DNS=(); IPS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --ip) IPS+=("$2"); shift 2 ;;
    *) DNS+=("$1"); shift ;;
  esac
done
[[ "$NAME" =~ ^[a-z0-9-]+$ ]] || { echo "Invalid name: $NAME" >&2; exit 1; }

umask 077
mkdir -p csr private
KEY="private/$NAME.key"; CSR="csr/$NAME.csr"; CNF="$(mktemp)"
trap 'rm -f "$CNF"' EXIT

{
  echo "[ req ]"; echo "default_md = sha256"; echo "prompt = no"
  echo "distinguished_name = dn"; echo "req_extensions = req_ext"
  echo "[ dn ]"; echo "C = DE"; echo "O = AI Security Demo Lab"; echo "OU = Lab Infrastructure"; echo "CN = ${DNS[0]}"
  echo "[ req_ext ]"; echo "subjectAltName = @alt_names"
  echo "[ alt_names ]"
  i=1; for d in "${DNS[@]}"; do echo "DNS.$i = $d"; i=$((i+1)); done
  i=1; for ip in "${IPS[@]}"; do echo "IP.$i = $ip"; i=$((i+1)); done
} > "$CNF"

if [[ -f "$KEY" ]]; then
  echo "Reusing existing key $KEY."
else
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out "$KEY"
fi
openssl req -new -key "$KEY" -config "$CNF" -out "$CSR"
openssl req -in "$CSR" -noout -verify
openssl req -in "$CSR" -noout -subject
openssl req -in "$CSR" -noout -text | grep -A1 "Subject Alternative Name" | tail -1 | sed "s/^ */SAN: /"
echo
echo "Key: pki/$KEY (stays on this system)   CSR: pki/$CSR → sign with 03-sign-csr.sh"
