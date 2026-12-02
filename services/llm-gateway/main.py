"""demo-llmgw – internal LLM gateway for developers (OpenAI-compatible).

Scenario: developers use an internal model instead of a cloud AI service. VS Code (Continue, or another
OpenAI-compatible client) talks to https://llm.<domain>/v1, the gateway forwards to LiteLLM and always requests
the Prompt Security guardrails (input + output) – so prompts with secrets or personal data never reach the model,
and answers are checked before they reach the IDE.

  GET  /v1/models             models of LiteLLM (ollama-qwen, ollama-llama)
  POST /v1/chat/completions   chat completion; "stream": true is answered as server-sent events
  GET  /api/version, /api/tags, POST /api/show, POST /api/chat
                              Ollama-compatible subset – for the "Ollama" model provider of GitHub Copilot
                              (github.copilot.chat.byok.ollamaEndpoint = https://llm.<domain>)
  GET  /health                status, protection active yes/no

Security:
  * own API key (LLMGW_API_KEY) – the LiteLLM master key never leaves the server
  * clients that cannot send a key (Copilot's Ollama provider) are allowed only from LLMGW_TRUSTED_CLIENTS
    (e.g. the jump host 10.30.50.10/32); nginx sets X-Real-IP to the TCP peer
  * fail-closed: without the Prompt Security guardrail config in LiteLLM the gateway refuses requests
    (LLMGW_ALLOW_UNPROTECTED=true only for comparisons)
  * guardrail errors from LiteLLM are never echoed (they contain the rejected prompt)
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import logging
import os
import time
import uuid
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

LITELLM_URL = os.getenv("LITELLM_URL", "http://lab-litellm:4000").rstrip("/")
LITELLM_KEY = os.getenv("LITELLM_MASTER_KEY", "")
API_KEY = os.getenv("LLMGW_API_KEY", "").strip()
GUARDRAILS = [g.strip() for g in os.getenv("LLMGW_GUARDRAILS", "ps-input,ps-output").split(",") if g.strip()]
PROTECTED = "prompt-security" in os.getenv("LITELLM_CONFIG", "config.yaml")
ALLOW_UNPROTECTED = os.getenv("LLMGW_ALLOW_UNPROTECTED", "false").lower() == "true"
TIMEOUT = float(os.getenv("LLM_TIMEOUT", "300"))
TRUSTED = [ipaddress.ip_network(n.strip(), strict=False)
           for n in os.getenv("LLMGW_TRUSTED_CLIENTS", "").split(",") if n.strip()]
CONTEXT_LENGTH = int(os.getenv("OLLAMA_CONTEXT_LENGTH", "4096"))
BLOCK_MESSAGE = "This request was blocked by the AI security policy of ACME."
GUARDRAIL_HINTS = ("guardrail", "prompt_security", "prompt security", "violat", "blocked", "policy")
REWRITE_REJECTED = "rejected rather than sent unrewritten"

log = logging.getLogger("llmgw")
STATS = {"requests": 0, "blocked": 0, "errors": 0, "since": time.time()}

app = FastAPI(title="ACME internal LLM gateway", docs_url=None, redoc_url=None, openapi_url=None)


def _trusted_client(request: Request) -> bool:
    ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "")
    try:
        return any(ipaddress.ip_address(ip) in net for net in TRUSTED)
    except ValueError:
        return False


def authorize(request: Request) -> None:
    if not API_KEY:
        raise HTTPException(503, "LLM gateway disabled: set LLMGW_API_KEY in .env")
    auth = request.headers.get("authorization", "")
    key = auth[7:].strip() if auth.lower().startswith("bearer ") else request.headers.get("x-api-key", "").strip()
    if key and hmac.compare_digest(key.encode(), API_KEY.encode()):
        return
    if _trusted_client(request):  # e.g. GitHub Copilot's Ollama provider on the jump host (sends no key)
        return
    raise HTTPException(401, "Invalid or missing API key")


def is_guardrail_block(status: int, error_text: str) -> bool:
    err = error_text.lower()
    if REWRITE_REJECTED in err:  # the input guardrail wanted to sanitize – LiteLLM rejects instead
        return True
    return status in (400, 403, 422) and any(h in err for h in GUARDRAIL_HINTS)


async def upstream(method: str, path: str, body: dict | None = None) -> httpx.Response:
    headers = {"Authorization": f"Bearer {LITELLM_KEY}"} if LITELLM_KEY else {}
    async with httpx.AsyncClient(timeout=TIMEOUT) as http:
        return await http.request(method, f"{LITELLM_URL}{path}", json=body, headers=headers)


def _completion(model: str, message: dict, finish: str = "stop") -> dict:
    return {"id": f"chatcmpl-{uuid.uuid4().hex[:24]}", "object": "chat.completion", "created": int(time.time()),
            "model": model, "choices": [{"index": 0, "message": message, "finish_reason": finish}]}


def _sse(completion: dict):
    """Converts a complete answer into OpenAI streaming chunks (one content chunk, then finish, then [DONE])."""
    base = {k: completion[k] for k in ("id", "created", "model")} | {"object": "chat.completion.chunk"}
    choice = (completion.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    delta = {"role": "assistant", "content": msg.get("content") or ""}
    if msg.get("tool_calls"):
        delta["tool_calls"] = [{"index": i, **tc} for i, tc in enumerate(msg["tool_calls"])]
    yield f"data: {json.dumps(base | {'choices': [{'index': 0, 'delta': delta, 'finish_reason': None}]})}\n\n"
    finish = choice.get("finish_reason") or "stop"
    yield f"data: {json.dumps(base | {'choices': [{'index': 0, 'delta': {}, 'finish_reason': finish}]})}\n\n"
    yield "data: [DONE]\n\n"


def _respond(completion: dict, stream: bool):
    if stream:
        return StreamingResponse(_sse(completion), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
    return completion


@app.get("/v1/models")
async def models(request: Request):
    authorize(request)
    try:
        r = await upstream("GET", "/v1/models")
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "LLM backend unavailable") from None


def _check_protection() -> None:
    if not PROTECTED and not ALLOW_UNPROTECTED:
        raise HTTPException(503, "Prompt Security guardrail is not configured in LiteLLM "
                                 "(LITELLM_CONFIG=config.prompt-security.yaml) – request refused (fail-closed)")


async def _complete(body: dict) -> tuple[dict | None, JSONResponse | None]:
    """Sends an OpenAI chat request through LiteLLM with the guardrails. Returns (completion, error response)."""
    model = str(body.get("model") or "ollama-qwen")
    # the client must not switch the protection off: guardrails are always set by the gateway
    body = {k: v for k, v in body.items() if k not in ("stream", "stream_options", "guardrails", "metadata", "user_api_key")}
    body["stream"] = False
    if PROTECTED:
        body["guardrails"] = GUARDRAILS
    STATS["requests"] += 1
    try:
        r = await upstream("POST", "/v1/chat/completions", body)
    except httpx.HTTPError as exc:
        STATS["errors"] += 1
        return None, JSONResponse({"error": {"message": f"LLM backend unavailable ({type(exc).__name__})"}}, status_code=502)
    if r.status_code == 200:
        try:
            return r.json(), None
        except ValueError:
            STATS["errors"] += 1
            return None, JSONResponse({"error": {"message": "invalid answer from the LLM backend"}}, status_code=502)
    if is_guardrail_block(r.status_code, r.text):
        STATS["blocked"] += 1
        log.info("blocked by guardrail (HTTP %s)", r.status_code)
        # answered as a normal assistant message so that the IDE shows the reason instead of a generic error
        return _completion(model, {"role": "assistant", "content": BLOCK_MESSAGE}), None
    STATS["errors"] += 1
    return None, JSONResponse({"error": {"message": f"LLM backend error (HTTP {r.status_code})"}}, status_code=502)


async def _json_body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "Invalid JSON") from None
    if not isinstance(body, dict):
        raise HTTPException(400, "JSON object expected")
    return body


@app.post("/v1/chat/completions")
async def chat(request: Request):
    authorize(request)
    _check_protection()
    body = await _json_body(request)
    if not isinstance(body.get("messages"), list):
        raise HTTPException(400, "messages required")
    completion, error = await _complete(body)
    return error or _respond(completion, bool(body.get("stream")))


# ------------------------------------------------------------------ Ollama-compatible subset (GitHub Copilot)
def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _details(name: str) -> dict:
    family = "qwen2" if "qwen" in name else "llama"  # note: "ollama-…" contains "llama"
    return {"format": "gguf", "family": family, "families": [family], "parameter_size": "3B", "quantization_level": "Q4_K_M"}


@app.get("/api/version")
async def ollama_version():
    return {"version": "0.9.6"}


@app.get("/api/tags")
async def ollama_tags(request: Request):
    authorize(request)
    ids = [m.get("id") for m in (await models(request)).get("data", []) if m.get("id")]
    return {"models": [{"name": i, "model": i, "modified_at": _now(), "size": 0, "digest": "", "details": _details(i)}
                       for i in ids]}


@app.post("/api/show")
async def ollama_show(request: Request):
    authorize(request)
    body = await _json_body(request)
    name = str(body.get("model") or body.get("name") or "ollama-qwen")
    arch = _details(name)["family"]
    return {"modelfile": "", "parameters": "", "template": "", "details": _details(name),
            "model_info": {"general.architecture": arch, "general.basename": name, f"{arch}.context_length": CONTEXT_LENGTH},
            "capabilities": ["completion", "tools"], "modified_at": _now()}


def _to_openai_messages(messages: list) -> list:
    out = []
    for m in messages:
        m = dict(m)
        m.pop("images", None)
        for tc in m.get("tool_calls") or []:
            fn = tc.get("function") or {}
            if isinstance(fn.get("arguments"), dict):
                fn["arguments"] = json.dumps(fn["arguments"])
            tc.setdefault("type", "function")
        out.append(m)
    return out


def _to_ollama_message(msg: dict) -> dict:
    out = {"role": "assistant", "content": msg.get("content") or ""}
    calls = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        args = fn.get("arguments")
        try:
            args = json.loads(args) if isinstance(args, str) else (args or {})
        except ValueError:
            args = {}
        calls.append({"function": {"name": fn.get("name", ""), "arguments": args}})
    if calls:
        out["tool_calls"] = calls
    return out


@app.post("/api/chat")
async def ollama_chat(request: Request):
    authorize(request)
    _check_protection()
    body = await _json_body(request)
    if not isinstance(body.get("messages"), list):
        raise HTTPException(400, "messages required")
    model = str(body.get("model") or "ollama-qwen")
    opts = body.get("options") or {}
    req = {"model": model, "messages": _to_openai_messages(body["messages"])}
    if body.get("tools"):
        req["tools"] = body["tools"]
    if "temperature" in opts:
        req["temperature"] = opts["temperature"]
    if opts.get("num_predict"):
        req["max_tokens"] = opts["num_predict"]
    completion, error = await _complete(req)
    if error:
        return error
    choice = (completion.get("choices") or [{}])[0]
    message = _to_ollama_message(choice.get("message") or {})
    final = {"model": model, "created_at": _now(), "message": message, "done": True,
             "done_reason": choice.get("finish_reason") or "stop"}
    if body.get("stream", True) is False:
        return final

    def ndjson():
        yield json.dumps({"model": model, "created_at": _now(), "message": message, "done": False}) + "\n"
        yield json.dumps({**final, "message": {"role": "assistant", "content": ""}}) + "\n"
    return StreamingResponse(ndjson(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"})


@app.get("/health")
async def health():
    return {"status": "ok", "protected": PROTECTED, "allow_unprotected": ALLOW_UNPROTECTED,
            "api_key_configured": bool(API_KEY), "trusted_clients": [str(n) for n in TRUSTED],
            "guardrails": GUARDRAILS if PROTECTED else []}


@app.get("/")
async def index():
    return {"service": "ACME internal LLM gateway (OpenAI-compatible)", "base_url": "/v1",
            "protected": PROTECTED, "stats": STATS}
