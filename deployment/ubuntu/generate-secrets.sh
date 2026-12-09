#!/usr/bin/env bash
# Fills empty secrets in .env with random values and sets DOCKER_GID.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ -f .env ]] || cp .env.example .env
chmod 600 .env
set_if_empty() {
  local key="$1" value="$2"
  grep -q "^${key}=" .env || echo "${key}=" >> .env
  if grep -qE "^${key}=$" .env; then
    sed -i "s|^${key}=$|${key}=${value}|" .env; echo "${key} set"
  fi
}
set_if_empty LITELLM_MASTER_KEY "sk-$(openssl rand -hex 24)"
set_if_empty LIFECYCLE_TOKEN "$(openssl rand -hex 32)"
set_if_empty POSTGRES_PASSWORD "$(openssl rand -hex 24)"
set_if_empty REDTEAM_API_KEY "$(openssl rand -hex 32)"
set_if_empty LLMGW_API_KEY "$(openssl rand -hex 32)"
set_if_empty LAB_ADMIN_PASSWORD "$(openssl rand -base64 18 | tr -d '/+=' | cut -c1-20)"
set_if_empty LAB_SESSION_SECRET "$(openssl rand -hex 32)"
set_if_empty WEBUI_SECRET_KEY "$(openssl rand -hex 32)"
for k in AGENTIC_OWNER_PASSWORD AGENTIC_RO_PASSWORD AGENTIC_RW_PASSWORD GITEA_ADMIN_PASSWORD GITEA_DEV_PASSWORD CICD_WEBHOOK_SECRET; do
  set_if_empty "$k" "$(openssl rand -hex 24)"
done
if [[ -S /var/run/docker.sock ]]; then
  gid="$(stat -c '%g' /var/run/docker.sock)"
  if grep -q '^DOCKER_GID=' .env; then sed -i "s/^DOCKER_GID=.*/DOCKER_GID=${gid}/" .env; else echo "DOCKER_GID=${gid}" >> .env; fi
  echo "DOCKER_GID=${gid} set"
fi
echo ".env ready (chmod 600). Enter PS_APP_ID manually when using SECURITY_MODE=api."
