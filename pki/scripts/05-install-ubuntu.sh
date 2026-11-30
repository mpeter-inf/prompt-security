#!/usr/bin/env bash
# Installs the root CA (system trust store) and the server certificate for nginx on the Ubuntu host.
#   sudo ./pki/scripts/05-install-ubuntu.sh demo [/etc/pslab/tls]
set -euo pipefail
cd "$(dirname "$0")/.."
NAME="${1:-demo}"; TLS_DIR="${2:-/etc/pslab/tls}"
[[ $EUID -eq 0 ]] || { echo "Please run with sudo." >&2; exit 1; }

install -m 644 root/root-ca.crt /usr/local/share/ca-certificates/pslab-root-ca.crt
update-ca-certificates

install -d -m 750 -o root -g 101 "$TLS_DIR"
install -m 644 -o root -g 101 "issued/$NAME.crt" "$TLS_DIR/server.crt"
# nginx (nginx-unprivileged) runs as UID/GID 101 → key readable only by root + group 101
install -m 640 -o root -g 101 "private/$NAME.key" "$TLS_DIR/server.key"
install -m 644 root/root-ca.crt "$TLS_DIR/root-ca.crt"
ls -l "$TLS_DIR"
echo "Done. Reload nginx: docker compose restart nginx"
