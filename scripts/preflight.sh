#!/usr/bin/env bash
# Pre-deployment checks for the Ubuntu Docker host. Read-only – changes nothing.
#   ./scripts/preflight.sh
# Exit code: 0 = ready, 1 = blocking problems found (warnings do not fail).
set -uo pipefail
cd "$(dirname "$0")/.."

FAIL=0; WARN=0
ok()   { printf '  \033[32m✔\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; WARN=$((WARN+1)); }
bad()  { printf '  \033[31m✘\033[0m %s\n' "$*"; FAIL=$((FAIL+1)); }
section() { printf '\n\033[1m%s\033[0m\n' "$*"; }

section "System"
. /etc/os-release 2>/dev/null || true
[[ "${ID:-}" == "ubuntu" ]] && ok "OS: ${PRETTY_NAME}" || warn "OS is ${PRETTY_NAME:-unknown} (tested on Ubuntu 24.04)"
cpus=$(nproc); mem_gb=$(awk '/MemTotal/ {printf "%d", $2/1024/1024}' /proc/meminfo)
disk_gb=$(df -BG --output=avail . | tail -1 | tr -dc '0-9')
(( cpus >= 8 )) && ok "CPU: ${cpus} vCPU" || { (( cpus >= 4 )) && warn "CPU: ${cpus} vCPU (8 recommended for CPU inference)" || bad "CPU: ${cpus} vCPU (min. 4)"; }
(( mem_gb >= 30 )) && ok "RAM: ${mem_gb} GB" || { (( mem_gb >= 15 )) && warn "RAM: ${mem_gb} GB (32 GB recommended; reduce OLLAMA_MEMORY / use one model)" || bad "RAM: ${mem_gb} GB (min. 16)"; }
(( disk_gb >= 40 )) && ok "Free disk: ${disk_gb} GB" || bad "Free disk: ${disk_gb} GB (min. 40 for images + models)"
grep -qE 'avx2' /proc/cpuinfo && ok "CPU supports AVX2 (fast llama.cpp kernels)" || warn "No AVX2 – Ollama inference will be very slow"

section "Docker"
if command -v docker >/dev/null; then
  ok "$(docker --version)"
  docker compose version >/dev/null 2>&1 && ok "$(docker compose version)" || bad "Docker Compose v2 plugin missing"
  docker info >/dev/null 2>&1 && ok "Docker daemon reachable" || bad "Docker daemon not reachable (user in group docker? re-login after install)"
else
  bad "Docker not installed – run: sudo ./deployment/ubuntu/install-docker.sh"
fi

section "Configuration (.env)"
if [[ -f .env ]]; then
  perm=$(stat -c '%a' .env); [[ "$perm" == "600" ]] && ok ".env permissions 600" || warn ".env permissions ${perm} (should be 600)"
  . ./scripts/load-env.sh; load_env .env
  for k in LITELLM_MASTER_KEY LIFECYCLE_TOKEN POSTGRES_PASSWORD AGENTIC_OWNER_PASSWORD AGENTIC_RO_PASSWORD AGENTIC_RW_PASSWORD \
           GITEA_ADMIN_PASSWORD GITEA_DEV_PASSWORD CICD_WEBHOOK_SECRET; do
    [[ -n "${!k:-}" ]] && ok "$k set" || bad "$k empty – run ./deployment/ubuntu/generate-secrets.sh"
  done
  if [[ "${SECURITY_MODE:-simulation}" == "api" ]]; then
    [[ -n "${PS_APP_ID:-}" ]] && ok "SECURITY_MODE=api with PS_APP_ID" || bad "SECURITY_MODE=api but PS_APP_ID empty"
  else
    warn "SECURITY_MODE=${SECURITY_MODE:-simulation} – Prompt Security decisions are simulated"
  fi
  if [[ "${LITELLM_CONFIG:-config.yaml}" == "config.prompt-security.yaml" && -z "${PROMPT_SECURITY_API_KEY:-}" ]]; then
    bad "LITELLM_CONFIG uses the guardrail but PROMPT_SECURITY_API_KEY is empty"
  fi
  sock_gid=$(stat -c '%g' /var/run/docker.sock 2>/dev/null || echo "?")
  [[ "${DOCKER_GID:-}" == "$sock_gid" ]] && ok "DOCKER_GID matches docker.sock ($sock_gid)" || bad "DOCKER_GID=${DOCKER_GID:-unset} but docker.sock group is $sock_gid"
else
  bad ".env missing – run: cp .env.example .env && ./deployment/ubuntu/generate-secrets.sh"
fi

section "TLS"
TLS_DIR="${TLS_DIR:-/etc/pslab/tls}"
if sudo -n test -f "$TLS_DIR/server.crt" 2>/dev/null || [[ -r "$TLS_DIR/server.crt" ]]; then
  crt=$(sudo -n cat "$TLS_DIR/server.crt" 2>/dev/null || cat "$TLS_DIR/server.crt")
  end=$(echo "$crt" | openssl x509 -noout -enddate | cut -d= -f2)
  days=$(( ( $(date -d "$end" +%s) - $(date +%s) ) / 86400 ))
  (( days > 30 )) && ok "server.crt valid for ${days} days" || warn "server.crt expires in ${days} days"
  sans=$(echo "$crt" | openssl x509 -noout -ext subjectAltName 2>/dev/null | tail -1)
  for h in demo chat agentic oss-agent code mcp git employees redteam llm webui; do
    [[ "$sans" == *"$h.${LAB_DOMAIN:-worklabs-acme.de}"* ]] || bad "SAN missing: $h.${LAB_DOMAIN:-worklabs-acme.de}"
  done
  [[ -r "$TLS_DIR/server.key" ]] || sudo -n test -f "$TLS_DIR/server.key" 2>/dev/null && ok "server.key present" || bad "server.key missing"
  owner=$(stat -c '%g:%a' "$TLS_DIR/server.key" 2>/dev/null || sudo -n stat -c '%g:%a' "$TLS_DIR/server.key" 2>/dev/null)
  [[ "$owner" == "101:640" ]] && ok "server.key group 101 / mode 640 (readable by nginx)" || warn "server.key is ${owner:-?} (expected 101:640 – see pki/scripts/05-install-ubuntu.sh)"
else
  bad "No certificate in $TLS_DIR – see README, section 'Certificates'"
fi

section "Network egress (HTTPS)"
check_host() {
  local url="$1" need="$2"
  local code; code=$(curl -s -o /dev/null -m 10 -w '%{http_code}' "$url" 2>/dev/null)
  local err=$?
  if [[ "$code" != "000" ]]; then ok "$url (HTTP $code)"; return; fi
  if curl -s -o /dev/null -m 10 -k "$url" 2>/dev/null; then
    warn "$url reachable only WITHOUT certificate check → TLS inspection: put the corporate CA into certs/extra-ca/*.crt"
  else
    [[ "$need" == "required" ]] && bad "$url not reachable (curl exit $err)" || warn "$url not reachable (only needed for: $need)"
  fi
}
check_host "https://eunorth.prompt.security" required
check_host "https://registry-1.docker.io/v2/" required
check_host "https://ghcr.io/v2/" required
check_host "https://pkg-containers.githubusercontent.com" required
check_host "https://registry.ollama.ai/v2/" required
check_host "https://pypi.org/simple/" required
check_host "https://files.pythonhosted.org" required
check_host "https://download.docker.com" "Docker installation"
check_host "https://api.openai.com" "cloud providers (optional)"

section "Firewall"
if command -v ufw >/dev/null && sudo -n ufw status >/dev/null 2>&1; then
  sudo -n ufw status | grep -q "Status: active" && ok "ufw active" || warn "ufw inactive – run deployment/ubuntu/configure-firewall.sh"
  sudo -n grep -q "BEGIN PSLAB DOCKER-USER" /etc/ufw/after.rules && ok "DOCKER-USER rules installed" || warn "DOCKER-USER rules missing (published ports bypass ufw)"
else
  warn "ufw status not readable (run with sudo rights to check)"
fi

printf '\n\033[1mResult:\033[0m %d blocking problem(s), %d warning(s)\n' "$FAIL" "$WARN"
exit $(( FAIL > 0 ))
