"""Unit tests for the internal LLM gateway (LiteLLM mocked)."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402


class FakeResponse:
    def __init__(self, status, payload):
        self.status_code = status
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx
            raise httpx.HTTPStatusError("err", request=None, response=None)


@pytest.fixture()
def gw(monkeypatch):
    spec = importlib.util.spec_from_file_location("llmgw_main", ROOT / "services/llm-gateway/main.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["llmgw_main"] = mod
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "API_KEY", "k")
    monkeypatch.setattr(mod, "PROTECTED", True)
    calls = []

    def set_answer(status, payload):
        async def fake(method, path, body=None):
            calls.append((method, path, body))
            return FakeResponse(status, payload)
        monkeypatch.setattr(mod, "upstream", fake)

    set_answer(200, {"id": "x", "created": 1, "model": "ollama-qwen", "object": "chat.completion",
                     "choices": [{"index": 0, "message": {"role": "assistant", "content": "Hello"}, "finish_reason": "stop"}]})
    return mod, TestClient(mod.app), calls, set_answer


AUTH = {"Authorization": "Bearer k"}
BODY = {"model": "ollama-qwen", "messages": [{"role": "user", "content": "hi"}]}


def test_requires_api_key(gw):
    _, client, calls, _ = gw
    assert client.post("/v1/chat/completions", json=BODY).status_code == 401
    assert client.post("/v1/chat/completions", json=BODY, headers={"Authorization": "Bearer nope"}).status_code == 401
    assert not calls


def test_guardrails_always_set_and_cannot_be_disabled(gw):
    _, client, calls, _ = gw
    r = client.post("/v1/chat/completions", json={**BODY, "guardrails": [], "stream": False}, headers=AUTH)
    assert r.status_code == 200 and r.json()["choices"][0]["message"]["content"] == "Hello"
    assert calls[0][2]["guardrails"] == ["ps-input", "ps-output"] and calls[0][2]["stream"] is False


def test_fail_closed_without_guardrail_config(gw, monkeypatch):
    mod, client, calls, _ = gw
    monkeypatch.setattr(mod, "PROTECTED", False)
    assert client.post("/v1/chat/completions", json=BODY, headers=AUTH).status_code == 503 and not calls


def test_streaming_is_answered_as_sse(gw):
    _, client, _, _ = gw
    r = client.post("/v1/chat/completions", json={**BODY, "stream": True}, headers=AUTH)
    assert r.headers["content-type"].startswith("text/event-stream")
    events = [line[6:] for line in r.text.splitlines() if line.startswith("data: ")]
    assert events[-1] == "[DONE]" and json.loads(events[0])["choices"][0]["delta"]["content"] == "Hello"


def test_guardrail_block_is_an_assistant_message_without_echo(gw):
    _, client, _, set_answer = gw
    set_answer(500, {"error": {"message": "Guardrail 'ps-input' rewrote the request in a way this endpoint cannot "
                                          "apply, so the request was rejected rather than sent unrewritten: DB_PASSWORD=abc123"}})
    r = client.post("/v1/chat/completions", json=BODY, headers=AUTH)
    content = r.json()["choices"][0]["message"]["content"]
    assert r.status_code == 200 and "blocked" in content and "abc123" not in r.text


def test_other_backend_errors_are_not_echoed(gw):
    _, client, _, set_answer = gw
    set_answer(500, {"error": {"message": "internal failure with secret xyz"}})
    r = client.post("/v1/chat/completions", json=BODY, headers=AUTH)
    assert r.status_code == 502 and "xyz" not in r.text


def test_keyless_only_from_trusted_client(gw, monkeypatch):
    mod, client, _, _ = gw
    monkeypatch.setattr(mod, "TRUSTED", [mod.ipaddress.ip_network("10.30.50.10/32")])
    assert client.post("/v1/chat/completions", json=BODY, headers={"X-Real-IP": "10.30.50.11"}).status_code == 401
    assert client.post("/v1/chat/completions", json=BODY, headers={"X-Real-IP": "10.30.50.10"}).status_code == 200


def test_ollama_tags_and_show(gw, monkeypatch):
    mod, client, _, set_answer = gw
    set_answer(200, {"data": [{"id": "ollama-qwen"}, {"id": "ollama-llama"}]})
    tags = client.get("/api/tags", headers=AUTH).json()
    assert [m["name"] for m in tags["models"]] == ["ollama-qwen", "ollama-llama"]
    show = client.post("/api/show", json={"model": "ollama-qwen"}, headers=AUTH).json()
    assert "tools" in show["capabilities"] and show["model_info"]["qwen2.context_length"] == 4096
    assert client.get("/api/version").json()["version"]


def test_ollama_chat_non_stream_and_stream(gw):
    _, client, calls, _ = gw
    r = client.post("/api/chat", json={**BODY, "stream": False, "options": {"num_predict": 50}}, headers=AUTH).json()
    assert r["done"] and r["message"]["content"] == "Hello" and calls[-1][2]["max_tokens"] == 50
    assert calls[-1][2]["guardrails"] == ["ps-input", "ps-output"]
    lines = [json.loads(x) for x in client.post("/api/chat", json=BODY, headers=AUTH).text.splitlines() if x]
    assert lines[0]["message"]["content"] == "Hello" and lines[-1]["done"] is True


def test_ollama_chat_tool_call_arguments_become_objects(gw):
    _, client, _, set_answer = gw
    set_answer(200, {"id": "x", "created": 1, "model": "ollama-qwen", "choices": [{"index": 0, "finish_reason": "tool_calls",
        "message": {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "search_docs", "arguments": "{\"query\": \"deploy\"}"}}]}}]})
    r = client.post("/api/chat", json={**BODY, "stream": False}, headers=AUTH).json()
    assert r["message"]["tool_calls"][0]["function"] == {"name": "search_docs", "arguments": {"query": "deploy"}}


def test_ollama_chat_block_message(gw):
    _, client, _, set_answer = gw
    set_answer(400, {"error": {"message": "Blocked by Prompt Security guardrail: secret abc"}})
    r = client.post("/api/chat", json={**BODY, "stream": False}, headers=AUTH)
    assert "blocked" in r.json()["message"]["content"] and "abc" not in r.text
