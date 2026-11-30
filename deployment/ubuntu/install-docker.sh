#!/usr/bin/env bash
# Installs Docker Engine + Compose v2 from the official Docker repository (Ubuntu 24.04).
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Please run with sudo." >&2; exit 1; }
apt-get update
apt-get install -y ca-certificates curl gnupg openssl make jq
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
. /etc/os-release
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
  > /etc/apt/sources.list.d/docker.list
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
# log rotation + no userland proxy
cat > /etc/docker/daemon.json <<'JSON'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "3" },
  "userland-proxy": false,
  "live-restore": true
}
JSON
systemctl enable --now docker
systemctl restart docker
if [[ -n "${SUDO_USER:-}" ]]; then usermod -aG docker "$SUDO_USER"; echo "$SUDO_USER added to group docker (log in again)."; fi
docker version --format 'Docker {{.Server.Version}}'; docker compose version
