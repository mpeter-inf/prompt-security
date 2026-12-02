"""demo-llmgw – internal LLM gateway for developers (OpenAI-compatible).

Scenario: developers use an internal model instead of a cloud AI service. VS Code (Continue, or another
OpenAI-compatible client) talks to https://llm.<domain>/v1, the gateway forwards to LiteLLM and always requests
the Prompt Security guardrails (input + output) – so prompts with secrets or personal data never reach the model,
and answers are checked before they reach the IDE.

  GET  /v1/models             models of LiteLLM (ollama-qwen, ollama-llama)
  POST /v1/chat/completions   chat completion; "stream": true is answered as server-sent events
  GET  /health                status, protection active yes/no

Security:
  * own API key (LLMGW_API_KEY) – the LiteLLM master key never leaves the server
  * fail-closed: without the Prompt Security guardrail config in LiteLLM the gateway refuses requests
    (LLMGW_ALLOW_UNPROTECTED=true only for comparisons)
  * guardrail errors from LiteLLM are never echoed (they contain the rejected prompt)
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import time
import uuid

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
BLOCK_MESSAGE = "This request was blocked by the AI security policy of ACME."
GUARDRAIL_HINTS = ("guardrail", "prompt_security", "prompt security", "violat", "blocked", "policy")
REWRITE_REJECTED = "rejected rather than sent unrewritten"

log = logging.getLogger("llmgw")
STATS = {"requests": 0, "blocked": 0, "errors": 0, "since": time.time()}

app = FastAPI(title="ACME internal LLM gateway", docs_url=None, redoc_url=None, openapi_url=None)


def authorize(request: Request) -> None:
    if not API_KEY:
        raise HTTPException(503, "LLM gateway disabled: set LLMGW_API_KEY in .env")
    auth = request.headers.get("authorization", "")
    key = auth[7:].strip() if auth.lower().startswith("bearer ") else request.headers.get("x-api-key", "").strip()
    if not key or not hmac.compare_digest(key.encode(), API_KEY.encode()):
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


@app.post("/v1/chat/completions")
async def chat(request: Request):
    authorize(request)
    if not PROTECTED and not ALLOW_UNPROTECTED:
        raise HTTPException(503, "Prompt Security guardrail is not configured in LiteLLM "
                                 "(LITELLM_CONFIG=config.prompt-security.yaml) – request refused (fail-closed)")
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "Invalid JSON") from None
    if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
        raise HTTPException(400, "messages required")
    stream = bool(body.get("stream"))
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
        return JSONResponse({"error": {"message": f"LLM backend unavailable ({type(exc).__name__})"}}, status_code=502)
    if r.status_code == 200:
        try:
            return _respond(r.json(), stream)
        except ValueError:
            STATS["errors"] += 1
            return JSONResponse({"error": {"message": "invalid answer from the LLM backend"}}, status_code=502)
    if is_guardrail_block(r.status_code, r.text):
        STATS["blocked"] += 1
        log.info("blocked by guardrail (HTTP %s)", r.status_code)
        # answered as a normal assistant message so that the IDE shows the reason instead of a generic error
        return _respond(_completion(model, {"role": "assistant", "content": BLOCK_MESSAGE}), stream)
    STATS["errors"] += 1
    return JSONResponse({"error": {"message": f"LLM backend error (HTTP {r.status_code})"}}, status_code=502)


@app.get("/health")
async def health():
    return {"status": "ok", "protected": PROTECTED, "allow_unprotected": ALLOW_UNPROTECTED,
            "api_key_configured": bool(API_KEY), "guardrails": GUARDRAILS if PROTECTED else []}


@app.get("/")
async def index():
    return {"service": "ACME internal LLM gateway (OpenAI-compatible)", "base_url": "/v1",
            "protected": PROTECTED, "stats": STATS}
