#!/usr/bin/env bash
# Builds and starts the AI Security Demo Lab.
#   ./deployment/ubuntu/deploy-lab.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
PROFILES="--profile homegrown --profile agentic --profile oss-agent --profile codeassist --profile employees --profile redteam --profile openwebui"

[[ -f .env ]] || { echo "No .env found. First run: cp .env.example .env && ./deployment/ubuntu/generate-secrets.sh" >&2; exit 1; }
. ./scripts/load-env.sh; load_env .env
TLS_DIR="${TLS_DIR:-/etc/pslab/tls}"
for f in server.crt server.key; do
  [[ -r "$TLS_DIR/$f" ]] || sudo test -f "$TLS_DIR/$f" || { echo "Missing: $TLS_DIR/$f (see README, section 'Certificates')" >&2; exit 1; }
done
if [[ "${SECURITY_MODE:-simulation}" == "api" && -z "${PS_APP_ID:-}" ]]; then
  echo "SECURITY_MODE=api, but PS_APP_ID is empty." >&2; exit 1
fi

echo "==> Building images"
docker compose $PROFILES build
echo "==> Starting core services"
docker compose up -d
echo "==> Creating demo module containers (not started – start them via the portal)"
docker compose $PROFILES up --no-start homegrown agentic-db agentic oss-agent code-git code llmgw employees redteam openwebui
echo "==> Pulling models (may take several minutes on the first run)"
docker compose logs -f ollama-init &
LOGPID=$!
until [[ "$(docker inspect -f '{{.State.Status}}' lab-ollama-init 2>/dev/null)" == "exited" ]]; do sleep 5; done
kill "$LOGPID" 2>/dev/null || true
[[ "$(docker inspect -f '{{.State.ExitCode}}' lab-ollama-init)" == "0" ]] || { echo "Model download failed" >&2; exit 1; }
docker compose ps
echo
echo "Portal: https://demo.${LAB_DOMAIN:-worklabs-acme.de}  (from the Windows jump host)"
