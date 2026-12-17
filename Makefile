COMPOSE := docker compose
MODULES := --profile homegrown --profile agentic --profile oss-agent --profile codeassist --profile employees --profile redteam --profile openwebui

.PHONY: test up module down logs ps reset build preflight probe probe-secrets probe-apps smoke smoke-full
test:            ## unit tests (no Docker)
	python3 -m pytest -q tests
build:
	$(COMPOSE) $(MODULES) build
up:              ## start core services
	$(COMPOSE) up -d
module:          ## create module containers (start via portal)
	$(COMPOSE) $(MODULES) up --no-start homegrown agentic-db agentic oss-agent code-git code llmgw employees redteam openwebui
down:
	$(COMPOSE) $(MODULES) down
logs:
	$(COMPOSE) logs -f --tail 100
ps:
	$(COMPOSE) $(MODULES) ps
reset:
	./deployment/ubuntu/reset-lab.sh

RUN_IN_PORTAL := $(COMPOSE) run --rm --no-deps -v ./scripts:/scripts:ro --entrypoint /usr/local/bin/ca-entrypoint.sh portal python
preflight:       ## pre-deployment checks of the host (read-only)
	./scripts/preflight.sh
probe:           ## probe the Prompt Security API and show how responses are interpreted
	$(RUN_IN_PORTAL) /scripts/ps_probe.py --raw --app $(or $(APP),default)
probe-secrets:   ## which demo secret formats the tenant's Secrets detector recognizes
	$(RUN_IN_PORTAL) /scripts/ps_probe.py --secrets --app $(or $(APP),default)
probe-apps:      ## which APP-ID each lab app uses (masked)
	$(RUN_IN_PORTAL) /scripts/ps_probe.py --apps
smoke:           ## post-deployment smoke test (modules, LLM, tool calling, Prompt Security, Gitea)
	$(RUN_IN_PORTAL) /scripts/smoke_test.py
smoke-full:      ## smoke test + all test catalogs
	$(RUN_IN_PORTAL) /scripts/smoke_test.py --catalog
