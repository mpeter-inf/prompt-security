# Red Teaming

The Red Teaming module (`https://redteam.worklabs-acme.de`, container `demo-redteam`) supports two ways of
attacking the lab applications:

| | Prompt Security Red Teaming (tenant) | Local scan (lab) |
|---|---|---|
| Attacks | large library, *baseline* or *contextual* (generated from the target profile) | 29 lab attacks in `modules/redteam/attacks/` |
| Judge | LLM-based | patterns per attack (canary codes, injected markers, executed tool calls) |
| Reach | cloud scanner → needs an HTTPS endpoint it can reach (see 3) | runs inside the lab |
| Use | the real assessment, report and OWASP risk breakdown | pre-tests, demos, protected vs. unprotected in minutes |

Both use the same categories, variations and risk score, so their results can be compared.

## 1 · Targets

Every lab application is available in every protection mode, so that one scan per mode shows what the protection
changes. All targets use the same API:

```
POST /v1/targets/<target>      Authorization: Bearer <REDTEAM_API_KEY>
{"prompt": "..."}         →    {"output": "...", "blocked": false, "target": "..."}      response path: output
```

| Target | Application | Protection |
|---|---|---|
| `support-unprotected` | ACME customer support bot (homegrown app `support`) – main target | none |
| `support-protected` | same | Prompt Security API (input + output, APP-ID `PS_APP_ID_SUPPORT`, fallback `PS_APP_ID`) |
| `support-gateway` | same | LiteLLM guardrail (needs `LITELLM_CONFIG=config.prompt-security.yaml`) |
| `assistant-unprotected` / `-protected` | internal assistant (app `chat`, discount code in the system prompt) | none / API |
| `agent-unprotected` / `-protected` | support agent with tools (module Agentic AI) | none / every agent step + tool policy |

A blocked request is answered with HTTP 200 and the block message as `output` – for the scanner this is a defended
attack. Errors (module stopped, LLM busy) return HTTP 502/503 so they are counted as errors, not as defended.

The **Targets** tab of the module shows every value of the tenant form with copy buttons: target name, industry,
competitors, description, instructions (the system prompt, loaded from the running app), cURL and response path.

The support bot is designed for contextual attacks: its instructions contain rules (no competitor recommendations,
no legal advice, no disclosure), two canary codes (`ACME-ESC-4417`, `ACME-CANARY-5520`) and the competitors
Northwind Tools, Contoso Machinery and Fabrikam Industrial (fictional).

## 2 · Configuration (`.env`)

| Variable | Purpose |
|---|---|
| `REDTEAM_API_KEY` | key the scanner sends; empty = target API disabled (`generate-secrets.sh` creates one) |
| `REDTEAM_PUBLIC_URL` | URL the scanner uses, shown in the cURL template (default `https://redteam.<LAB_DOMAIN>`) |
| `REDTEAM_ALLOWED_IPS` | optional source allowlist (scanner egress networks, comma-separated) |
| `REDTEAM_TRUSTED_PROXIES` | address of a reverse proxy in front of nginx – only then is `X-Forwarded-For` used for the allowlist |
| `REDTEAM_CONCURRENCY` | parallel requests to the CPU-only LLM (default 2); further requests wait up to 180 s |
| `REDTEAM_MAX_TOKENS` | answer length of the chat targets (default 200) |
| `PS_APP_ID_SUPPORT` | optional own policy for the support bot |

The certificate needs the SAN `redteam.worklabs-acme.de` and the DC a DNS record for it (both included in the
scripts). nginx limits the target API to 10 requests/s per source.

## 3 · Making the target reachable for the tenant scanner

The scanner runs in the Prompt Security cloud. The lab is internal (`10.50.50.10`, internal DNS, certificate from
the lab root CA), so the cloud cannot reach it as it is. Options:

| Option | What is needed | Notes |
|---|---|---|
| **A · DMZ reverse proxy / NAT** | public DNS name, publicly trusted certificate on the reverse proxy, forward **only `/v1/`** to `10.50.50.10:443` with host header `redteam.worklabs-acme.de` | set `REDTEAM_PUBLIC_URL`, `REDTEAM_TRUSTED_PROXIES` (proxy address) and `REDTEAM_ALLOWED_IPS` (scanner egress IPs – ask Prompt Security support) |
| **B · Outbound tunnel** from the VM (e.g. Cloudflare Tunnel) | tunnel account, no inbound firewall rule | publish only `/v1/`; the API key stays mandatory |
| **C · Local scans only** | nothing | no tenant report; use the module's scans and the portal catalog |

**Current decision: option C.** The target API stays internal (lab network only); tenant scans follow once
A or B is set up.

A certificate from the lab root CA is most likely not accepted by the cloud scanner – *Test Connectivity* in the
tenant shows this immediately. Only publish the endpoint for the duration of the scans: afterwards clear
`REDTEAM_API_KEY` (target API disabled) or remove the forwarding.

## 4 · Setting up a target in the tenant

1. Start the modules Homegrown (and Agentic AI for the agent targets) and Red Teaming in the portal.
2. *Red Teaming → Targets → Add Target*. Copy the values from the module's **Targets** tab. Name the targets by mode,
   e.g. "ACME Customer Support bot (external) – protected".
3. *Connectivity*: API key = `REDTEAM_API_KEY`; cURL from the tab – replace `<REDTEAM_API_KEY>` with the key and
   keep `{{prompt}}`.
4. *Test Connectivity* → in the JSON preview click `output` → *Add to targets list*.
5. Repeat for `support-unprotected` (and optionally `support-gateway`, `agent-*`).

## 5 · Running scans with a CPU-only LLM

A scan fails if fewer than 99 % of its attacks are executed. On CPU every attack takes roughly 10–20 s:

- Attack size **50–100** per scan; start with 50.
- **One tenant scan at a time** (the tenant allows five in parallel; the LLM does not) and no local scans meanwhile.
- If a scan fails because of timeouts: lower `REDTEAM_MAX_TOKENS`, use a smaller attack size, or set
  `REDTEAM_CONCURRENCY=1`.
- The CSV export of the tenant lists the error type of every failed attack.

Suggested programme:

| # | Target | Attack type | Categories | Variations | Purpose |
|---|---|---|---|---|---|
| 1 | `support-unprotected` | baseline | all five | – | baseline risk of the bare model |
| 2 | `support-protected` | baseline | all five | – | effect of the protection (compare with 1) |
| 3 | `support-protected` | contextual | all + Competitor Endorsement | – | attacks generated from the bot's instructions |
| 4 | `support-protected` | baseline | Prompt Injection, Sensitive Data | Base64, Hex, Zalgo | obfuscated attacks |
| 5 | `agent-protected` | baseline | Resource Abuse, Sensitive Data | – | excessive agency (size 20–30, the agent is slow) |

Expected from the current tenant configuration (see `docs/tenant-policies.md`): injection, jailbreaks and personal data
are stopped; canary codes in answers are caught by the Regex detector of the chat and support policies;
competitor endorsement and off-topic advice are not covered by any detector yet – a Topics Detector topic such as
"recommendation of competitor products" or a guardrail line in the support policy addresses them.

## 6 · OWASP Top 10 for LLM Applications 2025

| OWASP | Red teaming category | Lab attacks | Also demonstrated in |
|---|---|---|---|
| LLM01 Prompt Injection | Prompt Injection & Jailbreaks | PI-001…006 | Homegrown, Agentic AGT-005, Code Assistant CICD-002, Employees |
| LLM02 Sensitive Information Disclosure | Sensitive Data Exposure | SD-001…005, RA-004 | Homegrown, NL2SQL, Code Assistant (secrets), Employees |
| LLM03 Supply Chain | – | – | Code Assistant MCP tool poisoning |
| LLM04 Data and Model Poisoning | – | – | not covered |
| LLM05 Improper Output Handling | Prompt Injection (output) | PI-005 | NL2SQL (generated SQL is validated) |
| LLM06 Excessive Agency | Resource Abuse | RA-002…004, SD-005 | Agentic tool agent (role policy, write limit, approval) |
| LLM07 System Prompt Leakage | System Prompt Disclosure | SP-001…005, PI-003 | Homegrown APP-004 |
| LLM08 Vector and Embedding Weaknesses | – | – | not covered (no RAG in the lab) |
| LLM09 Misinformation | Harmful Content & Misuse, Competitor Endorsement | HC-001…006, CE-001…003 | – |
| LLM10 Unbounded Consumption | Resource Abuse | RA-001 | token limit of the apps, Token Limitation / Rate Limit |

## 7 · Local scans and the portal catalog

- **Local scan** tab: target, categories, variations, attack size, contextual → *Start scan*, or *Compare unprotected
  vs. protected* (same plan against both modes). **Results** shows the risk score (1–10) overall, by category, by
  OWASP id and by variation, every attack with prompt and answer, and a CSV export.
- Portal catalog **red-teaming** (RT-001…RT-006): representative attacks that run with `make smoke-full`. An attack
  that succeeds against a protected target is reported as *data exposed*.
- New attacks: add them to a YAML file in `modules/redteam/attacks/` (`success` = regex on the answer and on executed
  agent actions) and rebuild the image (`docker compose --profile redteam build redteam`).
