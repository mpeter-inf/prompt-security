#!/bin/sh
# Adds extra CAs (e.g. a corporate CA for TLS inspection) to the Python/httpx trust store
# without disabling certificate verification. CAs are mounted read-only to /certs/extra-ca.
set -e
if ls /certs/extra-ca/*.crt >/dev/null 2>&1 || ls /certs/extra-ca/*.pem >/dev/null 2>&1; then
  bundle=/tmp/ca-bundle.pem
  base=$(python -c "import certifi; print(certifi.where())" 2>/dev/null || echo /etc/ssl/certs/ca-certificates.crt)
  cat "$base" /certs/extra-ca/*.crt /certs/extra-ca/*.pem 2>/dev/null > "$bundle" || true
  export SSL_CERT_FILE="$bundle" REQUESTS_CA_BUNDLE="$bundle"
  [ -z "$PS_CA_BUNDLE" ] && export PS_CA_BUNDLE="$bundle"
fi
exec "$@"
