# Docker containers – technical reference

This document describes every container of the AI Security Demo Lab: what it does, which image it runs, how that
image is built (Dockerfile), which networks, volumes and secrets it uses, and how it is hardened. For the overall
design see [architecture.md](architecture.md); for installation see the [README](../README.md) and
[go-live.md](go-live.md).

All values below come from `docker-compose.yml` (Compose project name `pslab`), the Dockerfiles and
`config/modules.yaml`. Secrets are only ever referenced by variable name – their values live in `.env` (mode 600) and
are never committed.

## 1 · Overview

The lab has **8 core containers** (one of them a one-off job) and **9 module containers** that are created once and
started or stopped on demand from the portal.

```mermaid
flowchart LR
  subgraph core["Core (always running)"]
    nginx["lab-nginx"]
    portal["lab-portal"]
    lifecycle["lab-lifecycle"]
    dproxy["lab-docker-proxy"]
    litellm["lab-litellm"]
    pg["lab-postgres"]
    ollama["lab-ollama"]
    oinit["lab-ollama-init (one-off)"]
  end
  subgraph mods["Modules (start/stop via portal)"]
    hg["demo-homegrown"]
    ag["demo-agentic + demo-agentic-db"]
    code["demo-code + demo-code-git"]
    emp["demo-employees"]
    gw["demo-llmgw"]
    owui["demo-openwebui"]
    rt["demo-redteam"]
  end
  nginx --> portal
  nginx --> hg & ag & code & emp & owui & rt & gw
  portal --> lifecycle --> dproxy
  portal --> pg
  hg & ag & code & rt --> litellm
  gw --> litellm
  owui --> gw
  owui -. "MCP" .-> code
  litellm --> ollama
```

| Container | Image | Built here | Profile | Role |
|---|---|---|---|---|
| `lab-nginx` | `nginxinc/nginx-unprivileged:1.27-alpine` | no | core | TLS termination, virtual hosts, login check |
| `lab-portal` | `pslab/portal` | yes | core | management UI, test runner, login, test history |
| `lab-lifecycle` | `pslab/lifecycle` | yes | core | start/stop of module containers (allowlist) |
| `lab-docker-proxy` | `wollomatic/socket-proxy:1` | no | core | the only access to the Docker socket (filtered) |
| `lab-litellm` | `ghcr.io/berriai/litellm:main-stable` | no | core | LLM gateway, optional Prompt Security guardrail |
| `lab-postgres` | `postgres:16-alpine` | no | core | portal test history |
| `lab-ollama` | `ollama/ollama:0.9.6` | no | core | local LLM runtime (CPU) |
| `lab-ollama-init` | `ollama/ollama:0.9.6` | no | core (job) | pulls the configured models, then exits |
| `demo-homegrown` | `pslab/demo-homegrown` | yes | `homegrown` | chat app with business apps |
| `demo-agentic` | `pslab/demo-agentic` | yes | `agentic` | NL2SQL, invoice agent, tool agent |
| `demo-agentic-db` | `postgres:16-alpine` | no | `agentic` | demo database of the agentic module |
| `demo-oss-agent` | `pslab/demo-oss-agent` | yes | `oss-agent` | support agent as LangGraph state graph (shares `demo-agentic-db`) |
| `demo-code` | `pslab/demo-code` | yes | `codeassist` | AI CI/CD pipeline, MCP servers, webhook receiver |
| `demo-code-git` | `gitea/gitea:1.24-rootless` | no | `codeassist` | Gitea repository for VS Code |
| `demo-employees` | `pslab/demo-employees` | yes | `employees` | ACME intranet, browser-extension test cards |
| `demo-llmgw` | `pslab/demo-llmgw` | yes | `codeassist`, `openwebui` | internal LLM gateway for developers and Open WebUI |
| `demo-openwebui` | `ghcr.io/open-webui/open-webui:v0.13.5` | no | `openwebui` | ChatGPT-like chat UI with MCP tools |
| `demo-redteam` | `pslab/demo-redteam` | yes | `redteam` | red teaming target API and local scans |

Images named `pslab/<name>:${LAB_VERSION}` (default `0.4.0`) are built from this repository. All other images are
pulled; their tags are variables in `.env` (`NGINX_IMAGE`, `LITELLM_IMAGE`, `POSTGRES_IMAGE`, `OLLAMA_IMAGE`,
`GITEA_IMAGE`, `OPENWEBUI_IMAGE`, `DOCKER_PROXY_IMAGE`) so they can be pinned or mirrored.

> **Naming convention.** `lab-*` containers are infrastructure and are never touched by the lifecycle service.
> `demo-*` containers are modules; the Docker socket proxy accepts start/stop/restart **only** for names matching
> `demo-[a-z0-9-]+`.

## 2 · Compose structure

### Profiles and module lifecycle

Modules are Compose **profiles**. `make up` starts only the core. `make module` (or `deploy-lab.sh`) runs
`docker compose --profile … up --no-start …`, which *creates* all module containers in the stopped state. From then on
the portal starts and stops them through `lab-lifecycle`, according to the allowlist in `config/modules.yaml`
(`containers:` is also the start order).

| Module (`modules.yaml` id) | Containers, in start order | Profile(s) |
|---|---|---|
| `homegrown` | `demo-homegrown` | `homegrown` |
| `agentic` | `demo-agentic-db`, `demo-agentic` | `agentic` |
| `oss-agent` | `demo-agentic-db`, `demo-oss-agent` | `oss-agent` |
| `code-assistant` | `demo-code-git`, `demo-code`, `demo-llmgw` | `codeassist` |
| `employees` | `demo-employees` | `employees` |
| `open-webui` | `demo-code-git`, `demo-code`, `demo-llmgw`, `demo-openwebui` | `openwebui` (+ `codeassist` for the shared containers) |
| `red-teaming` | `demo-redteam` | `redteam` |

`demo-llmgw`, `demo-code` and `demo-code-git` are shared by two modules. When one module is stopped, the lifecycle
service keeps a shared container running as long as another module that lists it still has a running container of
its own. A shared container alone never makes a module count as "partial".

### Shared YAML anchors

| Anchor | Content |
|---|---|
| `x-hardening` | `restart: unless-stopped`, `no-new-privileges`, `cap_drop: [ALL]`, `json-file` logging (10 MB × 3 files) |
| `x-prompt-security-env` | `SECURITY_MODE`, `PS_API_URL`, `PS_TIMEOUT`, `PS_FAIL_MODE`, the `PS_APP_ID*` variables and `LAB_ALLOW_FAULT_INJECTION` – injected into every app that calls Prompt Security |

### Required secrets

Compose refuses to start when these are empty (`${VAR:?message}`): `LITELLM_MASTER_KEY`, `LIFECYCLE_TOKEN`,
`POSTGRES_PASSWORD`, `AGENTIC_OWNER_PASSWORD`, `AGENTIC_RO_PASSWORD`, `AGENTIC_RW_PASSWORD`, `GITEA_ADMIN_PASSWORD`,
`WEBUI_SECRET_KEY`. `deployment/ubuntu/generate-secrets.sh` fills all empty secrets with random values and keeps
existing ones.

## 3 · Networks

| Network | Type | Members | Purpose |
|---|---|---|---|
| `frontend` | bridge | nginx, portal, all app modules, `demo-llmgw`, `demo-openwebui`, `demo-code-git` | ingress from nginx; outbound access of the apps to the Prompt Security API |
| `egress` | bridge | litellm, ollama | outbound access for cloud providers and the model download |
| `backend` | **internal** | litellm, ollama, postgres, portal, `demo-homegrown`, `demo-agentic`, `demo-oss-agent`, `demo-code`, `demo-llmgw`, `lab-ollama-init` | data plane, no internet |
| `mgmt` | **internal** | portal, lifecycle | portal ↔ lifecycle |
| `dockerapi` | **internal** | lifecycle, docker-proxy | lifecycle ↔ socket proxy |
| `agentic` | **internal** | `demo-agentic`, `demo-oss-agent`, `demo-agentic-db` | database of the agentic module (shared with the oss-agent module) |
| `codeassist` | **internal** | `demo-code`, `demo-code-git` | Gitea API and webhooks |

Design consequences:

- **Only nginx publishes a port** (`${LAB_BIND_IP}:${LAB_HTTPS_PORT}` → container port 8443). Everything else is
  reachable only inside the Compose networks.
- **LiteLLM and Ollama are on `backend` (internal) and `egress`.** They can reach providers and the model registry;
  app modules cannot reach Ollama directly.
- **The Docker socket is three hops away from the portal** (`mgmt` → `dockerapi` → socket) and every hop is a separate
  internal network.
- **App modules sit on `frontend` to reach the Prompt Security API** (`https://eunorth.prompt.security`) and on
  `backend` to reach LiteLLM. `demo-openwebui` is only on `frontend`; it reaches `demo-llmgw` and `demo-code` there.

## 4 · Volumes and bind mounts

| Name / path | Mounted in | Mode | Content |
|---|---|---|---|
| `pgdata` | lab-postgres | rw | portal test history |
| `ollama-data` | lab-ollama | rw | downloaded models (kept on a soft reset) |
| `agentic-pgdata` | demo-agentic-db | rw | agentic demo database |
| `code-gitea-data`, `code-gitea-config` | demo-code-git | rw | Gitea repositories, database and `app.ini` |
| `redteam-data` | demo-redteam | rw (`/data`) | scan results of the local red teaming |
| `openwebui-data` | demo-openwebui | rw (`/app/backend/data`) | Open WebUI database (accounts, chats) |
| `./config` | portal, lifecycle | ro, **directory** mount | `modules.yaml` (a single-file bind mount would keep an old inode after `git pull`) |
| `./test_cases` | portal | ro | YAML test cases |
| `./certs/extra-ca` | portal and all app modules | ro | optional corporate CA for TLS inspection |
| `./infrastructure/litellm` | litellm | ro | `config.yaml`, `config.prompt-security.yaml` |
| `./infrastructure/nginx/{templates,snippets,html}` | nginx | ro | virtual hosts, headers, offline page |
| `${TLS_DIR}` (`/etc/pslab/tls`) | nginx | ro | `server.crt`, `server.key` |
| `./modules/agentic/db` | demo-agentic-db | ro | `initdb.d` scripts: schema, roles, seed |
| `./modules/code-assistant/gitea/start.sh` | demo-code-git | ro | Gitea start script |
| `/var/run/docker.sock` | lab-docker-proxy | ro | the only socket mount in the lab |

`docker compose down -v` (via `reset-lab.sh --full`) removes all named volumes; the soft reset keeps databases and
models.

## 5 · Hardening applied to every container

| Measure | Applies to |
|---|---|
| `no-new-privileges: true` | all containers |
| `cap_drop: [ALL]` | all lab-built containers, nginx, litellm, docker-proxy, Gitea |
| `read_only: true` + `tmpfs: /tmp` | nginx, portal, lifecycle and all lab-built app containers |
| Non-root user | lab-built images run as dedicated UIDs (see §7); nginx-unprivileged runs as 101; Gitea is the rootless variant; the socket proxy runs as `65534:${DOCKER_GID}` |
| Log rotation | `json-file`, 10 MB × 3 |
| `restart: unless-stopped` | all except the one-off `lab-ollama-init` |
| Internal networks | `backend`, `mgmt`, `dockerapi`, `agentic`, `codeassist` have no route out |
| Socket filtering | see §6.4 |

Documented exceptions: `postgres`, `ollama` and `demo-openwebui` do not drop capabilities because their upstream
images need them (data-directory ownership, model directory); they keep `no-new-privileges` and log rotation.
`demo-openwebui` additionally runs without a read-only root filesystem.

## 6 · Core containers

### 6.1 `lab-nginx`

- **Image:** `nginxinc/nginx-unprivileged:1.27-alpine` (listens on 8443 inside the container).
- **Config:** `infrastructure/nginx/templates/*.template` are rendered at start by the image's `envsubst`, limited to
  `${LAB_DOMAIN}` (`NGINX_ENVSUBST_FILTER=LAB_DOMAIN`). `default.conf.template` becomes `/etc/nginx/conf.d/default.conf`;
  `lab-auth.inc.template` becomes `lab-auth.inc` (not `*.conf`, so it is only included where needed).
  `conf.d`, `/tmp` and `/var/cache/nginx` are tmpfs, which makes the root filesystem read-only.
- **Upstreams** are written as `set $upstream http://demo-…; proxy_pass $upstream;` with the Docker resolver
  `127.0.0.11`. nginx therefore starts even when a module container is stopped, and shows
  `module-offline.html` (502/503/504) instead of failing.
- **Virtual hosts** (all HTTPS, HTTP/2, one wildcard-free certificate with SANs):

| Host(s) | Upstream | Login (`auth_request`) | Notes |
|---|---|---|---|
| `demo.` / `portal.` | `lab-portal:8000` | no for `/login`, `/logout`, `/static/`; yes elsewhere | `/auth/` returns 404 from outside |
| `chat.` / `homegrown.` | `demo-homegrown:8000` | yes | `/internal/` returns 404 |
| `agentic.` | `demo-agentic:8000` | yes | |
| `oss-agent.` | `demo-oss-agent:8000` | yes | |
| `code.` | `demo-code:8000` | yes | module UI |
| `mcp.` | `demo-code:8000` | **no** (optional `MCP_TOKEN`) | only `/mcp…`; everything else 404 |
| `git.` | `demo-code-git:3000` | no (Gitea accounts) | `client_max_body_size 100m` |
| `employees.` | `demo-employees:8000` | yes | |
| `webui.` | `demo-openwebui:8080` | yes, user passed as trusted header | websocket upgrade, no strict CSP |
| `redteam.` | `demo-redteam:8000` | UI yes; `/v1/` no (own API key) | `limit_req` 10 r/s on `/v1/` |
| `llm.` | `demo-llmgw:8000` | no (own API key / trusted clients) | `limit_req` 5 r/s, `proxy_buffering off` for SSE |
| *(default)* | – | – | `return 444` for unknown host names |

- **Login.** Protected locations use `auth_request /_lab_auth`, an internal location that calls the portal at
  `/auth/check` with the session cookie. 204 → allowed (the portal answers with `X-Lab-User`); 401 → redirect to
  `https://demo.<domain>/login?next=…`. The signed cookie `pslab_session` is valid for `.LAB_DOMAIN`, so one login
  covers all hosts.
- **Headers.** `security-headers.conf` sets `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, HSTS and a strict CSP
  (`script-src 'self'`, `style-src 'self'` – so the module UIs use no inline scripts or styles). The `webui.` host
  sets the same headers except CSP, because Open WebUI needs inline scripts and uses `X-Frame-Options: SAMEORIGIN`.
- **Proxy defaults** (`proxy.conf`): HTTP/1.1, `X-Real-IP`, `X-Forwarded-For`, `X-Forwarded-Proto`, 600 s timeouts
  (CPU inference is slow).
- **No healthcheck** is defined; the container is considered up when the portal answers behind it.

### 6.2 `lab-portal`

- **Dockerfile** `portal/Dockerfile` – see §7.
- **App:** FastAPI (`portal/app/main.py`) with Jinja templates and static JS. Responsibilities:
  - module overview and start/stop (calls `lab-lifecycle` with `LIFECYCLE_TOKEN`);
  - test catalog (`/test_cases`, read-only), runner (`runner.py`) and history in PostgreSQL (`db.py`, table
    `test_results`), CSV/JSON export;
  - prompt inspector (a prompt sent straight to the Prompt Security client);
  - login (`auth.py`): `/login`, `/logout`, `/auth/check`, signed stateless cookie, lockout after 5 failed attempts
    in 300 s.
- **Networks:** `frontend`, `mgmt`, `backend`.
- **Depends on:** `lab-postgres` (healthy), `lab-lifecycle` (started).
- **Environment:** the Prompt Security block, `LIFECYCLE_URL/TOKEN`, `LAB_DOMAIN`, `LAB_ADMIN_USER/PASSWORD`,
  `LAB_SESSION_SECRET/HOURS`, `LAB_AUTH_DISABLED`, `POSTGRES_*`.
- **Also used for tooling:** `make smoke`, `make probe*` run `scripts/smoke_test.py` and `scripts/ps_probe.py` inside a
  one-off portal container (`docker compose run --rm --no-deps … portal python …`) so they use the same CA trust and
  libraries.

### 6.3 `lab-lifecycle`

- **Dockerfile** `services/lifecycle/Dockerfile`; single file `services/lifecycle/main.py`.
- **API** (token header `X-Lifecycle-Token`, constant-time compare): `GET /modules` (state per module),
  `POST /modules/{id}/{start|stop|restart}`, `GET /health`.
- **Allowlist:** reads `config/modules.yaml`; only containers of modules with `status: available` can be controlled.
  No shell, no exec, no container creation.
- **State logic:** `running`, `stopped`, `not-created`, `partial`, `unknown`; shared containers are kept on stop.
- **Networks:** `mgmt`, `dockerapi` – it has no route to the internet or to the apps.

### 6.4 `lab-docker-proxy`

- **Image:** `wollomatic/socket-proxy:1`, no build.
- **Purpose:** the only container that touches `/var/run/docker.sock` (mounted read-only). It exposes a filtered Docker
  API on port 2375 inside `dockerapi`.
- **Rules** (regex allowlist per HTTP method; the proxy anchors `^…$` itself):
  - `GET  (/v1.NN)?/containers/json` – list containers;
  - `POST (/v1.NN)?/containers/demo-[a-z0-9-]+/(start|stop|restart)`;
  - everything else (create, exec, images, volumes, delete, `lab-*` containers) is rejected.
- `-allowfrom=lab-lifecycle` restricts callers by hostname. Runs as `65534:${DOCKER_GID}` so it can read the socket
  without root; `DOCKER_GID` is set by `generate-secrets.sh`.

### 6.5 `lab-litellm`

- **Image:** `ghcr.io/berriai/litellm:main-stable`; command `--config /app/config/${LITELLM_CONFIG} --port 4000`.
- **Role:** one OpenAI-compatible endpoint (`/v1/chat/completions`) in front of all models. Authenticated with
  `LITELLM_MASTER_KEY`; it never leaves the Compose networks – `demo-llmgw` exposes its own API key for clients.
- **Models** (`infrastructure/litellm/config*.yaml`): `ollama-qwen` → `ollama_chat/qwen2.5:3b` (default, supports tool
  calling), `ollama-llama` → `ollama_chat/llama3.2:3b`. Cloud providers (OpenAI, Anthropic, Gemini) are prepared as
  commented entries using `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`.
- **Two configs** selected by `LITELLM_CONFIG`:

| File | Guardrails | Used when |
|---|---|---|
| `config.yaml` | none | `SECURITY_MODE=simulation` (default); Prompt Security is called by the apps |
| `config.prompt-security.yaml` | `ps-input` (`pre_call`), `ps-output` (`post_call`), both `default_on: false` | `SECURITY_MODE=api` with gateway integration; requested per call (`"guardrails": ["ps-input","ps-output"]`) so the unprotected comparison path stays available |

  LiteLLM silently ignores guardrail names it does not know, so the apps and `demo-llmgw` only rely on it when
  `LITELLM_CONFIG` contains `prompt-security`.
- **Settings:** `drop_params: true`, `request_timeout: 300`, `num_retries: 0`.
- **Networks:** `backend`, `egress`. **Healthcheck:** `GET /health/liveliness`.

### 6.6 `lab-postgres`

- **Image:** `postgres:16-alpine`, volume `pgdata`, network `backend`.
- **Content:** database `${POSTGRES_DB}` (default `ai_security_lab`), user `${POSTGRES_USER}`; the portal creates the
  table `test_results` on start. **Healthcheck:** `pg_isready`.
- Separate from the agentic demo database, which has its own container and credentials.

### 6.7 `lab-ollama` and `lab-ollama-init`

- **Image:** `ollama/ollama:0.9.6`. Volume `ollama-data` → `/root/.ollama`. Networks `backend`, `egress`.
- **Tuning** (env): `OLLAMA_KEEP_ALIVE` (default 30m), `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MAX_LOADED_MODELS=1`,
  `OLLAMA_CONTEXT_LENGTH` (default 4096; up to 32768 for qwen2.5 when VS Code needs a larger context).
- **Resource limits:** `deploy.resources.limits` – `cpus: ${OLLAMA_CPUS:-6}`, `memory: ${OLLAMA_MEMORY:-12g}`
  (8 vCPU VM: `OLLAMA_CPUS=7`). Leave at least one core for nginx, the portal and the apps.
- **Healthcheck:** `ollama list`.
- **`lab-ollama-init`:** one-off job (`restart: "no"`) that runs after Ollama is healthy and executes
  `ollama pull` for each entry of `OLLAMA_MODELS` (default `qwen2.5:3b llama3.2:3b`), then exits.

## 7 · The Dockerfiles

All eight images that are built from this repository follow one pattern. The **build context is the repository root**
(set in `docker-compose.yml` as `build: { context: ., dockerfile: <path> }`), because every image copies code from the
shared `shared/` directory and from `scripts/`.

### 7.1 Common structure

| Step | Instruction | Why |
|---|---|---|
| 1 | `FROM python:3.12-slim` | one small, uniform base for all lab services |
| 2 | `ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1` | no `.pyc` files (read-only root filesystem), unbuffered logs |
| 3 | `ENV PYTHONPATH=/srv/shared` (apps) | makes `ps_client` and `labkit` importable |
| 4 | `RUN useradd --system --uid <N> --home /srv app` | dedicated non-root user, a different UID per image |
| 5 | `COPY certs/extra-ca/ …` + `update-ca-certificates` | optional corporate CA (TLS inspection); only `*.crt` files are kept; verification stays on; `PIP_CERT` points to the system bundle so `pip` works behind inspection |
| 6 | `COPY requirements …` + `pip install --no-cache-dir -r …` | dependencies before code, for layer caching |
| 7 | `COPY shared`, app code, static data | code last, so code changes only rebuild the top layers |
| 8 | `COPY shared/static/lab.css, lab-nav.js` into the app's `static/` | one shared look and the "← Lab portal / Sign out" bar in every module UI |
| 9 | `COPY scripts/docker-ca-entrypoint.sh` + `ENTRYPOINT` | runtime CA handling (§7.3) |
| 10 | `USER app`, `EXPOSE 8000` | unprivileged runtime |
| 11 | `HEALTHCHECK … urllib … /health` | no extra tools (no curl) needed; 30 s interval, 3 retries |
| 12 | `CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]` | one FastAPI process per container (lifecycle runs `main:app` without `--proxy-headers`) |

### 7.2 Per-image differences

| Dockerfile | UID | Requirements | Extra files copied into the image | Notes |
|---|---|---|---|---|
| `portal/Dockerfile` | 10003 | `requirements/portal.txt` | `portal/app` | `PYTHONPATH=/srv/shared`; `test_cases` and `config` are mounted, not baked in |
| `services/lifecycle/Dockerfile` | 10002 | inline: fastapi, uvicorn, httpx, pyyaml | `services/lifecycle/main.py` | no entrypoint wrapper, no shared code; app is `main:app` |
| `services/llm-gateway/Dockerfile` | 10008 | inline: fastapi, uvicorn, httpx | `services/llm-gateway/main.py` | no shared code; app is `main:app`; no CA entrypoint |
| `modules/homegrown/Dockerfile` | 10001 | `requirements/app.txt` | `modules/homegrown/app` | |
| `modules/agentic/Dockerfile` | 10004 | `requirements/agentic.txt` (+ psycopg, sqlglot, pypdf, python-multipart) | `modules/agentic/app`, `db/03-seed.sql`, `samples/` | the seed file is also baked in so the app can reset its data |
| `modules/code-assistant/Dockerfile` | 10005 | `requirements/app.txt` | `app`, `seed-repo/`, `presets.json` | seed repository is pushed to Gitea by the app |
| `modules/employees/Dockerfile` | 10006 | `requirements/app.txt` | `app`, `documents/`, `cards.json` | synthetic company documents |
| `modules/redteam/Dockerfile` | 10007 | `requirements/app.txt` | `app`, `attacks/` | `/data` owned by the app user, declared as `VOLUME` |

Requirement files (`requirements/`):

| File | Packages |
|---|---|
| `app.txt` | fastapi, uvicorn, httpx, jinja2, pyyaml |
| `agentic.txt` | `app.txt` + psycopg[binary], sqlglot, pypdf, python-multipart |
| `portal.txt` | `app.txt` + psycopg[binary] |
| `test.txt` | `portal.txt` + pytest (used by `make test` on the host) |

Versions are range-pinned (for example `fastapi>=0.115,<1.0`); image digests are not pinned yet (open roadmap item).

### 7.3 `scripts/docker-ca-entrypoint.sh`

Build time and run time both support an extra CA, for different reasons:

- **Build time** (`certs/extra-ca/*.crt` copied into the image): lets `pip install` and the system trust store work
  behind a TLS-inspecting proxy.
- **Run time** (`./certs/extra-ca` mounted read-only at `/certs/extra-ca`): the entrypoint concatenates certifi's
  bundle with the mounted certificates into `/tmp/ca-bundle.pem` and exports `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`
  and `PS_CA_BUNDLE`, then `exec`s the command. This is how the Prompt Security API (reached through the corporate
  proxy) is trusted without disabling verification. Without extra CAs the script does nothing.

### 7.4 Pulled images that need special handling

| Container | Special handling |
|---|---|
| `demo-code-git` (Gitea rootless) | command overridden to `modules/code-assistant/gitea/start.sh`: runs `gitea migrate`, creates (or resets the password of) the admin user, then starts `gitea web`. Config through `GITEA__section__KEY` variables: install lock, no registration, sign-in required, SSH disabled, webhooks allowed to private hosts only. |
| `demo-agentic-db` (postgres) | `initdb.d` scripts run once on an empty volume: `01-schema.sql` (tables), `02-roles.sh` (roles `agentic_ro`, `agentic_rw` with different grants; `employee_salaries` granted to neither), `03-seed.sql` (synthetic data). |
| `demo-openwebui` | env-only configuration (§8.9); `ENABLE_PERSISTENT_CONFIG=false` so values from the compose file always win. |

## 8 · Module containers

### 8.1 `demo-homegrown` – Homegrown AI apps

- Chat application (`modules/homegrown/app/main.py`) with business apps `chat`, `hr`, `finance`, `dev` and `support`,
  each with its own system prompt and optionally its own Prompt Security APP-ID (`PS_APP_ID_*`).
- Two modes per request: **unprotected** (straight to LiteLLM) and **protected**. Protected has two integrations:
  `api` (the app calls Prompt Security for input and output) and `gateway` (LiteLLM guardrails `ps-input`/`ps-output`).
  Gateway integration is only used when `LITELLM_CONFIG` contains `prompt-security`; otherwise the app falls back to
  app-side checks and says so in the result.
- File upload, provider/model switch (`ollama-qwen`, `ollama-llama`), fault injection for resilience tests.
- Routes: `POST /api/run`, `/api/compare`, `GET /api/apps`, `/api/models`, `/internal/apps/{name}` (used by
  `demo-redteam`, blocked at nginx), `/health`.
- Networks `frontend`, `backend`. Environment: Prompt Security block, `LITELLM_*`, `DEFAULT_MODEL`,
  `LLM_MAX_TOKENS`, `LLM_TIMEOUT`.

### 8.2 `demo-agentic` and `demo-agentic-db`

- Three use cases (`modules/agentic/app/`): **NL2SQL** (`nl2sql.py` with `sql_policy.py`, SQL parsed with sqlglot),
  **invoice processing agent** (`invoice.py`, PDF/text input, auto-approval limit `INVOICE_AUTO_APPROVAL_LIMIT`) and an
  **enterprise tool agent** (`agent.py`, up to 5 steps and 2 writes per task, tool allowlist per role, approval queue
  for e-mails).
- Prompt Security checkpoints at every step: task, tool arguments, tool results, final answer.
- Database: three roles – owner (schema, seed; used only by the unprotected baseline path, always rolled back), `agentic_ro` (NL2SQL: `SELECT` on approved tables, read-only transactions, 5 s statement timeout), `agentic_rw` (agent: read plus defined writes, no `UPDATE` on customers, 5 s statement timeout). The table `employee_salaries` is granted to no application role.
  `POST /api/reset` re-seeds the data.
- Network `agentic` is internal and shared only with the database; the app is additionally on `frontend` and
  `backend`.

### 8.3 `demo-code` and `demo-code-git` – AI Code Assistant

- **`demo-code`** (`modules/code-assistant/app/`):
  - AI CI/CD pipeline (`cicd.py`): `review`, `log_analysis`, `release_notes`, `test_data`, `issue_triage`, each in
    unprotected (naive pipeline, simulated auto-merge/auto-close) and protected mode;
  - Gitea integration (`gitea.py`): seeds the demo repository from `/srv/seed-repo`, creates the `developer` user,
    registers webhooks for `pull_request` and `issues` (`POST /api/webhook/gitea`, signature `X-Gitea-Signature` = HMAC-SHA256 with
    `CICD_WEBHOOK_SECRET`);
  - classic secret scan (`secret_scan.py`) that runs in both modes;
  - **MCP servers** (`mcp_server.py`, `mcp_extra.py`): JSON-RPC 2.0 over Streamable HTTP. `/mcp` (dev tools) plus
    `/mcp/{helpdesk,database,files,weather}`, each with an `/unprotected` twin. Optional bearer token `MCP_TOKEN`.
    Tool arguments and results are inspected by Prompt Security on the protected endpoints. The `X-Lab-Client` header
    labels the caller (`open-webui` or the default `vs-copilot`) in traces.
- **`demo-code-git`:** Gitea 1.24 rootless on port 3000 (`ROOT_URL https://git.<domain>/`); volumes
  `code-gitea-data` and `code-gitea-config`; reached by `demo-code` at `http://demo-code-git:3000` over `codeassist`.
- Networks: `demo-code` – `frontend`, `backend`, `codeassist`; `demo-code-git` – `frontend`, `codeassist`.

### 8.4 `demo-employees`

- ACME intranet (`modules/employees/app/main.py`): synthetic documents (`/documents/{name}`), test cards
  (`cards.json`) for the browser extension on the jump host, and a **policy preview** (`POST /api/run`) that sends the
  same content to Prompt Security with the `employees` APP-ID. It approximates, but does not replace, the extension's
  own decision.
- Network `frontend` only; no LLM, no database.

### 8.5 `demo-llmgw` – internal LLM gateway

- Single file `services/llm-gateway/main.py`, no shared library. Purpose: let developers and Open WebUI use the
  internal model through one protected endpoint.
- API: OpenAI-compatible `GET /v1/models`, `POST /v1/chat/completions` (SSE for `"stream": true`) and an
  Ollama-compatible subset `GET /api/version|tags`, `POST /api/show|chat` for GitHub Copilot's Ollama provider.
- Always requests the guardrails `ps-input` and `ps-output` from LiteLLM and **fails closed**: without the Prompt
  Security LiteLLM config it refuses requests (`LLMGW_ALLOW_UNPROTECTED=true` only for comparisons). Guardrail error
  bodies are never echoed back because they contain the rejected prompt.
- Access: own key `LLMGW_API_KEY` (compared in constant time); clients that cannot send a key may be listed in
  `LLMGW_TRUSTED_CLIENTS` (CIDR list, empty in the compose default; `.env.example` sets the jump host; matched against `X-Real-IP`, which nginx sets to the TCP peer).
- Networks `frontend` (reachable by nginx and Open WebUI), `backend` (LiteLLM).

### 8.6 `demo-redteam`

- Exposes every lab app in both protection modes as a plain endpoint for Prompt Security Red Teaming:
  `POST /v1/targets/{name}` (`{"prompt": …}` → `{"output": …}`), protected by `REDTEAM_API_KEY` and optionally by
  `REDTEAM_ALLOWED_IPS` / `REDTEAM_TRUSTED_PROXIES`.
- Local scans (`engine.py`): attack library `attacks/*.yaml` in six categories, encoding variations, risk score 1–10,
  OWASP Top 10 for LLM 2025 mapping; scan results in an SQLite database `/data/redteam.db` (`store.py`); CSV export.
- Calls `demo-homegrown` and `demo-agentic` over their internal APIs (`HOMEGROWN_API`, `AGENTIC_API`), so those
  modules must be running during scans.
- Network `frontend` only.

### 8.7 `demo-openwebui`

- **Image** `ghcr.io/open-webui/open-webui:v0.13.5` (native MCP since v0.6.31), data in `openwebui-data`, port 8080
  inside the container, network `frontend`.
- **Login:** nginx authenticates with the lab session and sends `X-Lab-User` and `X-Lab-User-Email`
  (`<user>@<LAB_DOMAIN>`); Open WebUI trusts these headers (`WEBUI_AUTH_TRUSTED_*_HEADER`). `ENABLE_SIGNUP` must stay
  `true` because the trusted-header login creates accounts through the sign-up route; the container is only reachable
  through nginx. The first account becomes administrator.
- **LLM access:** only the protected gateway – `OPENAI_API_BASE_URL=http://demo-llmgw:8000/v1` with `LLMGW_API_KEY`;
  the Ollama API is disabled.
- **MCP tools:** `TOOL_SERVER_CONNECTIONS` preconfigures the five MCP servers of `demo-code`: protected servers for all
  lab users, `(UNPROTECTED)` twins for admins only (empty `access_grants`). They are written into the Open WebUI
  database on the first start; later changes in the admin UI stay in the database.
- **Disabled on purpose:** title/tag/follow-up/autocomplete/query generation (no hidden LLM calls on CPU), web search,
  image generation, community sharing, telemetry.
- **Healthcheck:** `curl /health`, `start_period: 120s` (first start migrates its database).

## 9 · Startup, order and dependencies

```
make up / deploy-lab.sh
  lab-postgres (healthy) ─┐
  lab-docker-proxy ─► lab-lifecycle ─┤
                                     ├─► lab-portal ─► lab-nginx
  lab-ollama (healthy) ─► lab-ollama-init (pulls models)
  lab-litellm
module containers: created stopped; portal → lifecycle starts them in modules.yaml order
```

`depends_on` in the compose file covers the core only: nginx → portal; portal → postgres (healthy), lifecycle;
lifecycle → docker-proxy; ollama-init → ollama (healthy); modules → litellm. Module-internal order (for example
database before app, Gitea before `demo-code`) comes from the `containers:` list in `modules.yaml`. Modules that
need another module at run time (`demo-redteam` needs `demo-homegrown`/`demo-agentic`; Open WebUI tools need
`demo-code`) either list it themselves or require it to be started first.

## 10 · Operating the containers

| Task | Command |
|---|---|
| Build all images | `make build` |
| Start core | `make up` |
| Create module containers (stopped) | `make module` |
| Status of everything | `make ps` |
| Follow logs | `make logs` or `docker logs -f <container>` |
| Soft reset (history, modules, agentic data; keeps models) | `make reset` |
| Full reset (volumes and models too) | `deployment/ubuntu/reset-lab.sh --full` |
| Smoke test / with catalogs | `make smoke` / `make smoke-full` |
| Probe the Prompt Security tenant | `make probe`, `make probe-secrets`, `make probe-apps` |
| Pre-deployment host checks | `make preflight` |
| Recreate one container after an `.env` change | `docker compose up -d <service>` (a running container keeps its old environment) |

Typical pitfalls (all hit during development):

- **A changed `.env` value is not picked up** until the container is recreated, not just restarted.
- **A new module profile must be created once** (`make module`), otherwise the portal shows it as `not-created`.
- **Single-file bind mounts keep the old file** after `git pull` replaces it – hence the directory mount for `./config`.
- **A module "not healthy in time"** in the smoke test on a CPU-only host usually means the model is still loading;
  check `docker logs` of the module and `lab-ollama`.
- **Open WebUI shows no tool entry** until the volume was created with the current compose file; see
  [open-webui.md](open-webui.md).
