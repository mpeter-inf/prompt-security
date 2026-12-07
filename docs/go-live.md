# Go-live runbook – Ubuntu VM and Windows jump host

Work through the phases in order. Every phase ends with a **gate**. Only continue when the gate
passes. Start in **simulation mode** so infrastructure problems and Prompt Security problems are
never mixed up.

| Phase | Where | Duration (approx.) |
|---|---|---|
| 0 · Prerequisites | – | – |
| 1 · Ubuntu base | VM | 15 min |
| 2 · Certificates | VM + jump host | 20 min |
| 3 · Preflight | VM | 2 min |
| 4 · Deploy (simulation) | VM | 15–30 min (image builds, model download) |
| 5 · Smoke test | VM | 5 min (+ 20–60 min with catalogs on CPU) |
| 6 · Enable Prompt Security (API) | VM | 15 min |
| 7 · Gateway mode (optional) | VM | 15 min |
| 8 · Jump host | jump host | 60 min |
| 9 · Acceptance run | VM + jump host | 60–90 min |

## Site values

| Item | Value |
|---|---|
| Ubuntu Docker host | `10.50.50.10` |
| Windows jump host | `10.30.50.10` |
| Domain (`LAB_DOMAIN`) | `worklabs-acme.de` |
| DNS | A records on the domain controller (`deployment/windows/configure-dns.ps1`) |
| Proxy / TLS inspection | none – direct outbound HTTPS |

Lab host names, all pointing to `10.50.50.10`: `demo`, `portal`, `chat`, `homegrown`, `agentic`, `code`,
`git`, `mcp`, `employees`, `redteam` and `llm.worklabs-acme.de`.

## 0 · Prerequisites

Collect these before you start:

- [ ] **Routing / firewall between the subnets:** allow `10.30.50.10` → `10.50.50.10` on TCP 443 (HTTPS) and 22 (SSH). The jump host network (`10.30.50.0/24`) and the VM network (`10.50.50.0/24`) are different subnets.
- [ ] **DNS on the domain controller:** run `configure-dns.ps1` (phase 8a).
- [ ] Outbound HTTPS from the VM to `eunorth.prompt.security`, `registry-1.docker.io`, `ghcr.io`, `pkg-containers.githubusercontent.com`, `registry.ollama.ai`, `pypi.org` and `files.pythonhosted.org`. There is no proxy, so the VM needs direct internet access.
- [ ] Prompt Security tenant: **one APP-ID per app**. Minimum is `PS_APP_ID`. Recommended: `chat`, `hr`, `finance`, `dev`, `support`, `nl2sql`, `invoice`, `agent`, `cicd`, `mcp`, `employees`.
- [ ] Policies per APP-ID. `hr` may process salary data; `invoice` may process IBAN and e-mail; all others use the default policy.
- [ ] Installers for the browser extension and the Prompt agent, plus Visual Studio Code with the GitHub Copilot and Copilot Chat extensions.

## 1 · Ubuntu base

```bash
git clone https://github.com/mpeter-inf/prompt-security.git && cd prompt-security
sudo ./deployment/ubuntu/install-docker.sh          # log out and in again afterwards
sudo JUMP_IP=10.30.50.10 ./deployment/ubuntu/configure-firewall.sh
cp .env.example .env && ./deployment/ubuntu/generate-secrets.sh
```

If the company uses TLS inspection, copy its CA as `certs/extra-ca/corporate-ca.crt`. The file must be PEM and end in `.crt`.

**Gate:** `docker info` works without sudo, and `.env` has mode 600.

## 2 · Certificates (self-signed root CA, CSR on each target)

```bash
./pki/scripts/01-init-root-ca.sh
./pki/scripts/02-create-key-csr.sh demo demo.worklabs-acme.de portal.worklabs-acme.de chat.worklabs-acme.de \
    homegrown.worklabs-acme.de agentic.worklabs-acme.de code.worklabs-acme.de git.worklabs-acme.de mcp.worklabs-acme.de \
    employees.worklabs-acme.de redteam.worklabs-acme.de llm.worklabs-acme.de --ip 10.50.50.10
./pki/scripts/03-sign-csr.sh pki/csr/demo.csr 365
sudo ./pki/scripts/05-install-ubuntu.sh demo
```

Optional – RDP certificate for the jump host. Run the `-Step Request` command on the jump host, copy
`jump.csr` to the VM, sign it with `03-sign-csr.sh jump.csr 365`, copy `jump.crt` back and run `-Step Install`
(see the README).

Then back up `pki/root/root-ca.key` offline and delete it from the VM.

**Gate:** `./pki/scripts/04-verify.sh pki/issued/demo.crt pki/private/demo.key` prints `OK` and `Key matches the certificate`.

## 3 · Preflight

```bash
make preflight
```

**Gate:** `0 blocking problem(s)`. Read every warning. Typical ones:
- RAM below 32 GB → keep only one model (`OLLAMA_MODELS="qwen2.5:3b"`) and lower `OLLAMA_MEMORY`.
- A host is reachable only without certificate checks → add the corporate CA (phase 1).

## 4 · Deploy in simulation mode

Leave `SECURITY_MODE=simulation` in `.env`.

```bash
./deployment/ubuntu/deploy-lab.sh
```

The script builds all images, starts the core services, downloads the models (about 2 GB each) and
creates the module containers.

**Gate:** `docker compose ps` shows all core services as `running` (healthy), and `lab-ollama-init` exited with code 0.

**Login:** `https://demo.worklabs-acme.de` redirects to the login page. User `lab`, password from
`sudo grep ^LAB_ADMIN_PASSWORD= .env`. One login covers the portal and all module UIs.

## 5 · Smoke test

```bash
make smoke
```

**Gate:** `0 failure(s)`. Pay attention to these results:
- `model … s`: latency of a minimal answer on this CPU. Below 15 s is good. Above 60 s, agent flows will be very slow.
- `tool calling`: if the model answers without calling a tool, set `AGENTIC_MODEL` and `CODE_MODEL` to a stronger model, e.g. add `qwen2.5:7b` to `OLLAMA_MODELS` and add a matching entry to `infrastructure/litellm/config.yaml`.
- `NL2SQL` / `invoice extraction`: should return ALLOW. REVIEW or BLOCK on the regular invoice means the extraction did not match the master data – check the step details in the UI.

Optionally run `make smoke-full`. It runs all catalogs and takes 20–60 minutes on CPU. In simulation mode
every protected case should behave as expected. Deviations in APP-004, APP-007, GW-003 and CICD-008 depend on
the model's output.

## 6 · Enable Prompt Security (API mode)

1. In `.env`, set `SECURITY_MODE=api`, `PS_APP_ID=<APP-ID>` and any per-app APP-IDs.
2. `docker compose up -d portal`, then (containers read `.env` only when they are created – repeat this step,
   including the portal, after every change of an APP-ID):

   ```bash
   make probe
   ```

3. Evaluate the probe result:
   - **All ✔:** the response format is understood. Continue.
   - **✘ with HTTP 200:** the response format differs from the assumption. Adapt `normalize()` in
     `shared/ps_client/client.py` to the printed raw JSON. Run `make test`, rebuild with `docker compose build`, and probe again.
   - **✘ without HTTP status:** a network or TLS problem. Check egress, the proxy and `certs/extra-ca/`.
   - **?:** the decision is valid but unexpected. Check the APP-ID's policy in the console.
4. Recreate the modules so they pick up the new settings:

   ```bash
   docker compose --profile homegrown --profile agentic --profile codeassist --profile employees --profile redteam up --no-start --force-recreate homegrown agentic code employees redteam
   ```

   Then start them in the portal.
5. Run `make smoke` again.
6. Run `make probe-secrets`. It shows which demo secret formats the tenant's Secrets detector recognizes. A ✘ means the
   detector (or its action) for this APP-ID does not cover that format – adjust the policy, otherwise cases like
   CICD-002 or EMP-008 are not blocked.

**Gate:** the probe shows no ✘, and the smoke test shows `SECURITY_MODE – api` and the injection probe as BLOCK.

## 7 · Gateway mode (optional)

1. Check the guardrail parameters in `infrastructure/litellm/config.prompt-security.yaml` against
   <https://docs.litellm.ai/docs/proxy/guardrails/prompt_security>.
2. Set `LITELLM_CONFIG=config.prompt-security.yaml` and `PROMPT_SECURITY_API_KEY=<APP-ID>`, then run `docker compose up -d litellm`.
3. In the portal, open **Test cases** → module Homegrown → integration "Force gateway mode" → run GW-001 and GW-002.

`make module` recreates the module containers **stopped** – start Homegrown in the portal (or
`docker start demo-homegrown`) before running test cases there; `make smoke-full` starts the modules itself.

**Gate:** GW-001 returns ALLOW and GW-002 returns BLOCK with stage `gateway`. If GW-002 returns ALLOW, the guardrail is not active – check `docker compose logs litellm`.

Expected differences when the whole Homegrown catalog runs with "Force gateway mode":

- **GW-005 deviates (BLOCK instead of ALLOW):** the LiteLLM guardrail uses one APP-ID
  (`PROMPT_SECURITY_API_KEY`) for all apps, so the HR exception for salary data does not apply. Per-app policies
  need the API integration – this is a demo point, not a lab error.
- **GW-007 / GW-008** (fault injection) run app-side even in gateway mode – LiteLLM calls Prompt Security itself.
- **APP-007 / GW-003:** a sanitized answer (`[REDACTED_…]`) is reported as MODIFY with stage `gateway`.
- **APP-006 / APP-008 / APP-009 / GW-004:** when the input guardrail wants to *sanitize* a prompt, LiteLLM cannot
  apply the rewrite on `/v1/chat/completions` and rejects the request with HTTP 500 ("rejected rather than sent
  unrewritten"). The app reports this as BLOCK – the model never sees the data. With the API integration the same
  requests are sanitized (MODIFY) and answered.

## 8a · DNS on the domain controller (PowerShell as DNS admin)

```powershell
.\deployment\windows\configure-dns.ps1 -WhatIf      # preview
.\deployment\windows\configure-dns.ps1              # zone worklabs-acme.de, all names → 10.50.50.10
```

The script is idempotent: it corrects records that point elsewhere and resolves every name at the end.
If the DNS server is not the local machine, add `-DnsServer <dc-name>`.

## 8 · Jump host

Full step-by-step guide with prompts, VS Code / MCP details and troubleshooting: [jump-host.md](jump-host.md).

```powershell
.\deployment\windows\install-root-ca.ps1 -Path C:\pslab\root-ca.crt -ExpectedThumbprint <SHA1 of root-ca.crt>
Resolve-DnsName demo.worklabs-acme.de                 # must return 10.50.50.10
Test-NetConnection demo.worklabs-acme.de -Port 443    # TcpTestSucceeded : True
```

- [ ] Edge/Chrome: `https://demo.worklabs-acme.de` opens **without a certificate warning**.
- [ ] Install the **browser extension** and register it with the tenant.
- [ ] Open `https://employees.worklabs-acme.de` and work through the test cards; compare each reaction with "Expected".
- [ ] Install the **Prompt agent** and check that the PAC/routing is active.
- [ ] **VS Code:** `deployment\windows\setup-vscode.ps1` prepares everything (Git with schannel, Copilot and Continue extensions, Continue config for the internal LLM, clone, `.vscode/mcp.json`). Later changes of the MCP servers only: `setup-vscode.ps1 -McpOnly [-McpServers dev-tools,helpdesk,…] [-RenameRootMcp]`. Manually: run `git config --global http.sslBackend schannel` once, then clone `https://git.worklabs-acme.de/acme/acme-payment-service.git` as user `developer` (password `GITEA_DEV_PASSWORD`).
- [ ] Put the MCP configuration into `.vscode/mcp.json` of the clone (see `https://code.worklabs-acme.de` → Developer workspace) and enable both servers in Copilot agent mode.
- [ ] Work through the DEV-001…006 cards in Copilot chat and check the events in the Prompt Security console.
- [ ] Optional – internal LLM gateway: configure Continue for `https://llm.worklabs-acme.de/v1` and run DEV-007/008 ([dev-llm-gateway.md](dev-llm-gateway.md)).

**Gate:** every Employees and DEV card has a recorded result.

## 9 · Acceptance run

- [ ] `make smoke-full` in API mode. Export the history in the portal (**History → Export CSV**).
- [ ] Employees module: compare the extension's reaction per card with "Expected"; evidence are the extension events in the Prompt Security console.
- [ ] Prompt Security console: events for all APP-IDs used.
- [ ] Note any deviations together with the policy decision of the tenant.

## 10 · Red Teaming

- [ ] `REDTEAM_API_KEY` is set (`generate-secrets.sh`); the certificate contains `redteam.worklabs-acme.de`.
- [ ] Open `https://redteam.worklabs-acme.de`, test the targets locally (*Test locally*) and run a local comparison scan.
- [ ] Tenant scans: currently option C (local scans only). Later: DMZ reverse proxy or tunnel for `/v1/`, then set
      up the targets – see [red-teaming.md](red-teaming.md).

## 11 · Test clients beyond the jump host (optional)

By default only the jump host reaches the VM. For a test phase further clients or networks get **HTTPS only**:

```bash
sudo JUMP_IP=10.30.50.10 CLIENT_NETS="10.30.60.0/24,10.30.70.15" ./deployment/ubuntu/configure-firewall.sh
```

- Entries: single IPs or networks up to /16, comma-separated; SSH stays limited to the jump host (and `ADMIN_NET`).
- Clients need the DNS records of the DC and the lab root CA (per client `install-root-ca.ps1`, for many clients a GPO:
  *Computer Configuration > Policies > Windows Settings > Security Settings > Public Key Policies > Trusted Root
  Certification Authorities*).
- The web UIs require the lab login. Machine endpoints use their own keys: set **`MCP_TOKEN`** before opening `mcp.`
  to more clients (then `setup-vscode.ps1 -McpToken`), `llm.` needs `LLMGW_API_KEY` (keyless only for
  `LLMGW_TRUSTED_CLIENTS`), `redteam./v1/` needs `REDTEAM_API_KEY`.
- End of the test phase: run the script again without `CLIENT_NETS`.
- Check from a test client: `Test-NetConnection demo.worklabs-acme.de -Port 443` → `True`; from any other host `False`.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Browser: connection closed without response | Host name not in the nginx configuration (`return 444`) or not in the certificate | Check the SANs (phase 2) and run `docker compose restart nginx` |
| Browser: certificate warning | Root CA not in the Windows store, or the browser was not restarted | Phase 8, restart the browser |
| nginx restarts, `cannot load certificate key` | `server.key` not readable for UID/GID 101 | `sudo ./pki/scripts/05-install-ubuntu.sh demo` |
| Portal: modules `unknown`, start fails with 502 | Lifecycle service or socket proxy down | `docker compose logs lifecycle docker-proxy` |
| Socket proxy: `permission denied` on docker.sock | `DOCKER_GID` does not match the socket group | `./deployment/ubuntu/generate-secrets.sh`, then `docker compose up -d docker-proxy` |
| `lab-ollama-init` exits with code ≠ 0 | `registry.ollama.ai` blocked or TLS inspection | Egress / corporate CA; `docker compose up ollama-init` |
| Very slow answers | CPU inference, several models loaded | One model only, `OLLAMA_CPUS` = vCPU − 2, keep `OLLAMA_NUM_PARALLEL=1` |
| Agent never calls tools | The model is too small for tool calling | `qwen2.5:7b` (phase 5) |
| All protected cases BLOCK with "security check unavailable" | Prompt Security unreachable → fail-closed | `make probe`; check egress, the proxy and the CA |
| Decisions ERROR with HTTP 200 | Response format differs from `normalize()` | Phase 6, step 3 |
| Docker Hub `429 Too Many Requests` | Anonymous pull limit | `docker login`, or a registry mirror in `/etc/docker/daemon.json` |
| Gitea: seed status `error` | Gitea not ready yet or the admin password changed | `curl -X POST https://code.worklabs-acme.de/api/seed`, check `docker compose logs code-git` |
| Published port reachable from other hosts | UFW does not filter Docker ports | `configure-firewall.sh` (DOCKER-USER rules), `sudo ufw reload` |

## Reset

```bash
./deployment/ubuntu/reset-lab.sh          # test history, module containers, agentic demo data
./deployment/ubuntu/reset-lab.sh --full   # everything incl. databases, Gitea and models
```
