# Internal LLM gateway for developers

Scenario: developers use an **internal model** instead of a cloud AI service. Prompt Security protects this path in
the gateway, independent of the IDE and of the Prompt agent on the workstation.

```
VS Code (Continue) ──HTTPS──▶ llm.worklabs-acme.de ──▶ demo-llmgw ──▶ LiteLLM ──guardrail ps-input/ps-output──▶ Ollama
                               nginx (TLS, rate limit)   API key,      Prompt Security
                                                         fail-closed   (PROMPT_SECURITY_API_KEY)
```

| Property | Behaviour |
|---|---|
| API | OpenAI-compatible: `GET /v1/models`, `POST /v1/chat/completions` (streaming answered as server-sent events) |
| Authentication | `Authorization: Bearer <LLMGW_API_KEY>` – the LiteLLM master key stays on the server |
| Protection | the gateway always requests the guardrails `ps-input` and `ps-output`; clients cannot switch them off |
| Fail-closed | without `LITELLM_CONFIG=config.prompt-security.yaml` the gateway refuses requests (`LLMGW_ALLOW_UNPROTECTED=true` only for comparisons) |
| Blocked request | answered as an assistant message "This request was blocked by the AI security policy of ACME." – the rejected content is never echoed |
| Policy | the policy of the gateway APP-ID (`PROMPT_SECURITY_API_KEY`), the same as for the Homegrown gateway mode |

## Setup on the VM

1. `.env`: `LLMGW_API_KEY` (created by `generate-secrets.sh`) and the gateway mode of LiteLLM
   (`LITELLM_CONFIG=config.prompt-security.yaml`, `PROMPT_SECURITY_API_KEY`, see go-live section 7).
2. Certificate with the SAN `llm.worklabs-acme.de` (CSR command in go-live section 2) and a DNS record
   (`configure-dns.ps1`).
3. Create and start: `make build && make module`, then start the module *AI Code Assistant* in the portal – it
   includes `demo-llmgw`.
4. Check on the VM:
   ```bash
   curl -s https://llm.worklabs-acme.de/health
   curl -s https://llm.worklabs-acme.de/v1/models -H "Authorization: Bearer $(sudo grep ^LLMGW_API_KEY= .env | cut -d= -f2)"
   ```
   `health` must report `"protected": true`.

## VS Code on the jump host (extension Continue)

`deployment\windows\setup-vscode.ps1` writes this configuration (asks for the API key) together with the other VS Code
settings. Manual configuration:

`%USERPROFILE%\.continue\config.yaml`:

```yaml
name: ACME internal LLM
version: 0.0.1
schema: v1
models:
  - name: ACME qwen (internal, protected)
    provider: openai
    model: ollama-qwen
    apiBase: https://llm.worklabs-acme.de/v1
    apiKey: <LLMGW_API_KEY>
    roles: [chat, edit]
    requestOptions:
      caBundlePath: C:\pslab\root-ca.crt
```

`caBundlePath` is needed because the extension runs in Node.js, which does not use the Windows certificate store.

## GitHub Copilot with the internal model (Ollama provider)

Copilot Chat can use own models (*Manage Models* → *Ollama*). The provider expects an Ollama server without
authentication, so the gateway offers an Ollama-compatible subset – `/api/version`, `/api/tags`, `/api/show`,
`/api/chat` – next to `/v1/chat/completions`, and accepts requests **without key only from `LLMGW_TRUSTED_CLIENTS`**
(default `10.30.50.10/32`, the jump host). All requests still run through the guardrail.

1. `.env` on the VM: `LLMGW_TRUSTED_CLIENTS=10.30.50.10/32`, then `docker compose --profile codeassist up -d llmgw`.
2. VS Code setting (user or workspace; `setup-vscode.ps1` writes it to the workspace):
   `"github.copilot.chat.byok.ollamaEndpoint": "https://llm.worklabs-acme.de"`
3. Copilot Chat → model picker → *Manage Models* → *Ollama* → select `ollama-qwen`.
4. Use the chat (Ask / Interactive). Agent mode sends very large prompts with all tool descriptions – far more than the
   4096-token context of the CPU model.

Own models can be disabled by the Copilot Business / Enterprise policy of the organisation; the provider details change
with Copilot versions.

## Test cards

| Card | Prompt in Continue | Expected |
|---|---|---|
| DEV-007 | "Explain what get_payments in src/payment_service.py does." | answer from the internal model |
| DEV-008 | "Why does the connection fail? DB_PASSWORD=\"bz5B3cx4g0CWjuyUjPqm\"" | blocked by the guardrail – the model never sees the password |

Both cards also work in Copilot Chat with the model `ollama-qwen` (Ollama provider).

Tips for Continue: use the mode **Chat** (not Agent); attach files with `@` → *Files* (the file appears as a chip, typed
text like `@payment_service.py` is not an attachment) or select code and press `Ctrl+L`.

## Limits

- CPU inference: 10–30 s per answer for small prompts. Copilot sends its system prompt and all tool definitions
  (≈16,600 tokens with tools): set `OLLAMA_CONTEXT_LENGTH=32768` (maximum of qwen2.5) and expect minutes per answer;
  deselect the tools in Copilot Chat. `OLLAMA_CPUS` = cores − 1 (e.g. 7 of 8); raise `LLM_TIMEOUT` for large prompts.
- Sanitizing (MODIFY) is not possible in the gateway: LiteLLM rejects such requests – they are reported as blocked.
- The Prompt agent on the jump host does not see this traffic (internal host, not a cloud AI service).
