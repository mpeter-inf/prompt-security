#!/usr/bin/env bash
# Resets the lab. Default: test history, module containers and agentic demo data (models are kept).
#   ./deployment/ubuntu/reset-lab.sh          # soft reset
#   ./deployment/ubuntu/reset-lab.sh --full   # delete everything incl. databases and models
set -euo pipefail
cd "$(dirname "$0")/../.."
PROFILES="--profile homegrown --profile agentic --profile oss-agent --profile codeassist --profile employees --profile redteam --profile openwebui"
if [[ "${1:-}" == "--full" ]]; then
  read -r -p "Delete all containers, databases AND models? [y/N] " ok
  [[ "$ok" =~ ^[yY]$ ]] || exit 1
  docker compose $PROFILES down -v
else
  docker compose $PROFILES rm -sf homegrown agentic oss-agent agentic-db code
  docker volume rm -f pslab_agentic-pgdata >/dev/null
  docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "TRUNCATE test_results"' || true
  docker compose $PROFILES up --no-start homegrown agentic-db agentic oss-agent code-git code llmgw employees redteam openwebui
fi
echo "Reset completed."
