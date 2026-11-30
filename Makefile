COMPOSE := docker compose
MODULES := --profile homegrown --profile agentic --profile codeassist --profile employees

.PHONY: test up module down logs ps reset build
test:            ## unit tests (no Docker)
	python3 -m pytest -q tests
build:
	$(COMPOSE) $(MODULES) build
up:              ## start core services
	$(COMPOSE) up -d
module:          ## create module containers (start via portal)
	$(COMPOSE) $(MODULES) up --no-start homegrown agentic-db agentic code-git code employees
down:
	$(COMPOSE) $(MODULES) down
logs:
	$(COMPOSE) logs -f --tail 100
ps:
	$(COMPOSE) $(MODULES) ps
reset:
	./deployment/ubuntu/reset-lab.sh
