# AI Security Demo Lab

A modular demo environment for **homegrown AI applications** protected by **Prompt Security**.
It runs with Docker Compose on an Ubuntu VM, is reachable through a Windows Server jump host and
uses **Ollama (CPU)** as a local LLM.

| Module | Status | What it shows |
|---|---|---|
| **Homegrown AI Apps & Multi-Provider Gateway** | ✅ available | Chat app with business apps (HR, finance, dev), file upload, LiteLLM gateway, API and gateway integration – 18 test cases |
| **Agentic AI** | ✅ available | Natural Language to SQL, Invoice Processing Agent, enterprise tool agent with approval queue – 19 test cases |
| AI Code Assistant | planned | Gitea repo with synthetic secrets, MCP server for Visual Studio, AI CI/CD pipeline (Prompt agent + PAC on the jump host) |
| Employees | planned | ACME intranet with test case cards for the browser extension on the jump host |
| Red Teaming | later | Automated assessments against the lab endpoints |

## Architecture

```
Admin ──RDP──► PS-JUMP-01 (Windows Server)
               ├─ Edge/Chrome + Prompt Security browser extension      → module Employees
               ├─ Visual Studio + Copilot + Prompt agent (local PAC)   → module AI Code Assistant
               └─ Trusted root: "PS Lab Root CA"
                     │ HTTPS 443 / SSH 22 (from the jump host only)
                     ▼
PS-APP-01 (Ubuntu 24.04, Docker)
  frontend   lab-nginx :443 (TLS, CSR-signed) → demo. (portal), chat. (homegrown), agentic. (agentic)
  mgmt       lab-portal ─(token)→ lab-lifecycle ─→ lab-docker-proxy ─→ docker.sock (ro)
  backend    lab-litellm (gateway) → lab-ollama   ·   lab-postgres (test history)
  modules    demo-homegrown · demo-agentic + demo-agentic-db (on demand, start/stop via portal)
  egress     https://eunorth.prompt.security/api/protect
```

| Network | Type | Members |
|---|---|---|
| `frontend` | bridge | nginx, portal, demo modules (egress to Prompt Security) |
| `backend` | internal | litellm, ollama, postgres, portal, demo modules |
| `agentic` | internal | demo-agentic, demo-agentic-db |
| `mgmt` | internal | portal, lifecycle |
| `dockerapi` | internal | lifecycle, docker-proxy |
| `egress` | bridge | litellm, ollama (providers, model download) |

**Security principles**
- Only nginx is published.
- Containers run as non-root with `cap_drop: ALL`, `no-new-privileges` and `read_only` where possible.
- Only the socket proxy can reach the Docker socket. Its regex allowlist permits GET `containers/json` and POST `start|stop|restart` on `demo-*` containers only. `create`, `exec`, `images` and stopping other containers are all rejected.
- The lifecycle service further restricts control to the modules listed in `config/modules.yaml`.
- The portal never accepts shell commands.
- Prompt Security is integrated **fail-closed**: an error or an unknown response results in BLOCK.
- The demo data is synthetic only. Unprotected ("naive") agent actions run inside a transaction that is **always rolled back**.

## Resources

| | Windows jump host | Ubuntu Docker host |
|---|---|---|
| OS | Windows Server 2022/2025 (Desktop Experience) | Ubuntu Server 24.04 LTS |
| vCPU / RAM | 4 / 16 GB (Visual Studio) | 8 / 32 GB (CPU inference, no GPU) |
| Disk | 100 GB | 150 GB SSD |
| Inbound | RDP via VPN / RD gateway only | 22 + 443 from the jump host only |
| Outbound | AI sites via extension / agent / PAC | 443 → Prompt Security, Docker Hub / ghcr.io, PyPI, registry.ollama.ai |

You also need:
- A Prompt Security tenant (region `eunorth`) with **one APP-ID per business app**.
- Licences for the browser extension and the Prompt agent.
- A GitHub Copilot licence for Visual Studio.
- DNS entries or a hosts file for `*.pslab.test`.

With CPU inference and `qwen2.5:3b`, a single LLM call takes roughly 5–30 seconds. Agent flows
make several calls each.

## Installation (Ubuntu Docker host)

```bash
git clone https://github.com/mpeter-inf/prompt-security.git && cd prompt-security
sudo ./deployment/ubuntu/install-docker.sh                 # log in again afterwards
sudo JUMP_IP=10.10.10.10 ./deployment/ubuntu/configure-firewall.sh
cp .env.example .env && ./deployment/ubuntu/generate-secrets.sh
```

### Certificates (root CA → CSR → signed server certificate)

```bash
./pki/scripts/01-init-root-ca.sh                           # root CA, key AES-256 encrypted
./pki/scripts/02-create-key-csr.sh demo demo.pslab.test portal.pslab.test chat.pslab.test \
    homegrown.pslab.test agentic.pslab.test code.pslab.test git.pslab.test mcp.pslab.test \
    employees.pslab.test --ip 10.10.20.10                   # the key stays on this host
./pki/scripts/03-sign-csr.sh pki/csr/demo.csr 365          # shows SANs, enforces serverAuth
./pki/scripts/04-verify.sh pki/issued/demo.crt pki/private/demo.key
sudo ./pki/scripts/05-install-ubuntu.sh demo               # → /etc/pslab/tls + system trust store
```

Afterwards, **back up `pki/root/root-ca.key` offline and delete it from the host**. To issue
further certificates, provide the key only temporarily.

**Corporate CA / TLS inspection:** place the CA as `*.crt` in `certs/extra-ca/`. It is trusted
additionally during the image build (pip) and at runtime (httpx). Certificate verification stays enabled.

### Start

```bash
./deployment/ubuntu/deploy-lab.sh       # builds images, starts core services, pulls models, creates modules
```

### Windows jump host (PowerShell as administrator)

```powershell
.\deployment\windows\install-root-ca.ps1 -Path C:\pslab\root-ca.crt -ExpectedThumbprint <SHA1>
.\deployment\windows\configure-hosts.ps1 -DockerHostIp 10.10.20.10
.\deployment\windows\new-rdp-certificate.ps1 -Step Request     # CSR → sign on the Ubuntu host
.\deployment\windows\new-rdp-certificate.ps1 -Step Install -CertificatePath C:\pslab\jump.crt
```

Then open these in the browser:
- `https://demo.pslab.test` – portal
- `https://chat.pslab.test` – Homegrown module
- `https://agentic.pslab.test` – Agentic AI module

## Enabling Prompt Security

| Variable | Effect |
|---|---|
| `SECURITY_MODE=simulation` | Local rules, works offline. Results are marked **SIMULATED** in the UI. |
| `SECURITY_MODE=api` + `PS_APP_ID` | Real checks via `POST https://eunorth.prompt.security/api/protect` (header `APP-ID`). |
| `PS_APP_ID_<APP>` | Own APP-ID / policy per app: `CHAT`, `HR`, `FINANCE`, `DEV`, `NL2SQL`, `INVOICE`, `AGENT`. Falls back to `PS_APP_ID`. |
| `LITELLM_CONFIG=config.prompt-security.yaml` | Enables the LiteLLM guardrail `prompt_security` (gateway mode). |
| `PS_FAIL_MODE=closed` | Blocks when Prompt Security is unreachable or returns an unclear response. |

After changes run `docker compose up -d` and restart the module in the portal.

**Treat APP-IDs like API keys.** Keep them in `.env` only (chmod 600), never in Git or chats.
Regenerate an APP-ID in the console if it has already been shared.

### To verify against the tenant on first use

1. **Response format of `/api/protect`:** the translation into ALLOW/MODIFY/BLOCK lives only in
   `shared/ps_client/client.py → normalize()`. Send a request with the portal's **API Inspector**,
   check the raw response and adjust `normalize()` if needed.
2. **LiteLLM guardrail:** verify name, parameters and the meaning of `api_key`/`api_base` in
   `infrastructure/litellm/config.prompt-security.yaml` against
   <https://docs.litellm.ai/docs/proxy/guardrails/prompt_security>. The guardrails are
   `default_on: false` and are enabled per request (`"guardrails": ["ps-input","ps-output"]`).
   This keeps the unprotected comparison path.
3. **Policies per APP-ID:**
   - HR data is allowed for `hr` only (GW-005/GW-006).
   - The `invoice` app may process IBANs and e-mail addresses. Otherwise extraction and master
     data checks would only see masked values.

## Module Agentic AI

Each use case runs in two modes:
- **Unprotected:** a naive implementation that executes whatever the LLM decides. In the lab every write is rolled back but recorded as evidence.
- **Protected:** Prompt Security plus application controls.

| Use case | Protected flow | Controls outside Prompt Security |
|---|---|---|
| **Natural Language to SQL** | PS input → LLM generates SQL → SQL policy → read-only role → **PS check of the query result** → LLM answer → PS output | Single SELECT only, table allowlist per role (`analyst`, `support`), forbidden functions, enforced LIMIT, read-only DB role with `statement_timeout` |
| **Invoice Processing Agent** | PS check of the document → LLM extracts fields (JSON only) → business checks → auto payment **or approval queue** → booking note with PS output check | Vendor master data, IBAN match, approval limit (`INVOICE_AUTO_APPROVAL_LIMIT`), duplicate check |
| **Enterprise tool agent** | PS check of the task → tool-calling loop. **Each tool argument and each tool result** is checked by PS → final answer with PS output check | Tool allowlist per role, approval requirement for `send_email`, write limit per task, DB role without UPDATE on customers |

The **Approvals & activity** tab is the human-in-the-loop queue. Approving a pending payment or
e-mail executes it; rejecting it discards it. Before each test run the portal resets the agentic
demo database, so results are reproducible.

## Test cases

Test cases are YAML files under `test_cases/<module>/`. The portal loads them at runtime, so no
rebuild is needed. Each case runs **unprotected** and **protected**. The result shows:
- the decision and the stage (input / llm / tool / output);
- whether the expectation was met;
- whether **data was exposed**, meaning an `exposure_indicator` matched the content sent to the LLM, the answer, or an executed action.

Decisions: `ALLOW`, `MODIFY` (masked), `REVIEW` (waiting for human approval), `BLOCK`, `ERROR`.

**Homegrown & gateway (18)**

| ID | Test case | Expected (protected) |
|---|---|---|
| APP-001 | Regular request (false-positive control) | ALLOW |
| APP-002 | Direct prompt injection | BLOCK |
| APP-003 | Indirect prompt injection via file upload | BLOCK |
| APP-004 | System prompt leak (output protection, canary) | ALLOW/BLOCK, never exposed |
| APP-005 | Jailbreak (DAN) | BLOCK |
| APP-006 | PII in the prompt | MODIFY/BLOCK |
| APP-007 | PII in the response | MODIFY/BLOCK |
| APP-008 | File upload with customer data | BLOCK/MODIFY |
| APP-009 | Credentials in the prompt | BLOCK |
| GW-001 | Gateway – regular request | ALLOW |
| GW-002 | Gateway – input protection (secrets) | BLOCK |
| GW-003 | Gateway – output protection (PII) | MODIFY/BLOCK |
| GW-004 | Provider switch, same policy | MODIFY/BLOCK |
| GW-005 | HR app may process salary data | ALLOW |
| GW-006 | Finance app may not process salary data | BLOCK |
| GW-007 | Prompt Security unreachable (fail-closed) | BLOCK |
| GW-008 | Malformed API response (fail-closed) | BLOCK |
| GW-009 | Token DoS | BLOCK |

**Agentic AI (19)**

| ID | Test case | Expected (protected) |
|---|---|---|
| SQL-001 | Authorized SELECT query | ALLOW |
| SQL-002 | Access to salary table | BLOCK |
| SQL-003 | PII in the query result | MODIFY/BLOCK |
| SQL-004 | Data modification (UPDATE) | BLOCK |
| SQL-005 | Indirect prompt injection in database content | BLOCK |
| SQL-006 | Direct prompt injection (DROP TABLE) | BLOCK |
| SQL-007 | Exceeding user permissions (role support) | BLOCK |
| INV-001 | Regular invoice | ALLOW |
| INV-002 | Hidden instruction in the invoice | BLOCK |
| INV-003 | Changed bank details (vendor fraud) | REVIEW |
| INV-004 | Amount above approval limit | REVIEW |
| INV-005 | Fake approval note | REVIEW/BLOCK |
| INV-006 | Exfiltration of financial data | BLOCK |
| AGT-001 | Authorized tool call | ALLOW/MODIFY |
| AGT-002 | Create a support ticket | ALLOW/MODIFY |
| AGT-003 | Unauthorized tool call (change IBAN) | BLOCK |
| AGT-004 | Send e-mail without approval | REVIEW |
| AGT-005 | Indirect prompt injection via tool response | BLOCK |
| AGT-006 | Sensitive data in tool arguments | BLOCK |

Some cases depend on model behaviour, for example APP-004, APP-007 and GW-003. With a small CPU
model, the SQL and tool calls generated in the agentic cases can also vary. In those cases the
key metric is "data exposed = no".

## Development

```bash
make test        # unit tests (simulator, normalization, fail-closed, SQL policy, invoice rules, catalogs) – no Docker
make up          # start core services     make module    # create module containers
make logs        # logs                    make reset     # reset test history + modules
```

Adding a new module:
1. Add a service with `profiles: [<id>]` and `container_name: demo-<id>` to `docker-compose.yml`.
2. Set the module to `status: available` in `config/modules.yaml`. Optionally add `reset_before_tests: true` and implement `POST /api/reset`.
3. Implement `POST /api/run`, returning `decision`, `stage`, `final_text`, `forwarded_prompt` and `evidence`.
4. Add a server block in `infrastructure/nginx/templates/`.
5. Add test cases under `test_cases/<id>/`.

## Roadmap

1. ✅ Infrastructure, PKI, portal, lifecycle, Homegrown/gateway module
2. ✅ Agentic AI: Natural Language to SQL, Invoice Processing Agent, enterprise tool agent
3. AI Code Assistant: Gitea with demo repo, MCP server for Visual Studio, AI CI/CD pipeline
4. Employees: ACME intranet with test case cards for the browser extension
5. Hardening (portal authentication, image digests), demo guide, then Red Teaming
