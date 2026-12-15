"""Open WebUI pipe for demo-homegrown: model ids, request, rendering, admin gate."""

import asyncio
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
httpx = pytest.importorskip("httpx")
pytest.importorskip("pydantic")

spec = importlib.util.spec_from_file_location("homegrown_pipe", ROOT / "modules/homegrown/openwebui/homegrown_pipe.py")
pipe_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pipe_mod)


def test_models_cover_every_app_and_mode():
    ids = {p["id"] for p in pipe_mod.Pipe().pipes()}
    assert ids == {f"{a}-{m}" for a, _ in pipe_mod.APPS for m in pipe_mod.MODES}


def test_apps_match_demo_homegrown():
    src = (ROOT / "modules/homegrown/app/main.py").read_text(encoding="utf-8")
    for app, _ in pipe_mod.APPS:
        assert f'    "{app}": {{' in src


def test_parse_model_id():
    assert pipe_mod.parse_model_id("homegrown_pipe.support-protected") == ("support", "protected")
    with pytest.raises(ValueError):
        pipe_mod.parse_model_id("homegrown_pipe.nope-protected")


def test_last_user_text_handles_parts():
    msgs = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"},
            {"role": "user", "content": [{"type": "text", "text": "c"}, {"type": "image_url"}]}]
    assert pipe_mod.last_user_text(msgs) == "c"


def _run(pipe, body, user, handler, monkeypatch):
    real = httpx.AsyncClient
    monkeypatch.setattr(pipe_mod.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return asyncio.run(pipe.pipe(body, user))


def test_request_and_rendering(monkeypatch):
    seen = {}

    def handler(request):
        seen["url"], seen["json"] = str(request.url), __import__("json").loads(request.content)
        return httpx.Response(200, json={"decision": "BLOCK", "stage": "input", "final_text": "blocked",
                                         "input_check": {"decision": "BLOCK", "reason": "Prompt Injection"},
                                         "forwarded_prompt": None, "integration": "api", "model": "ollama-qwen"})

    body = {"model": "homegrown_pipe.support-protected", "messages": [{"role": "user", "content": "hi"}]}
    out = _run(pipe_mod.Pipe(), body, {"email": "u@x.de", "role": "user"}, handler, monkeypatch)
    assert seen["url"] == "http://demo-homegrown:8000/api/run"
    assert seen["json"] == {"prompt": "hi", "app": "support", "mode": "protected", "integration": "api", "user": "u@x.de"}
    assert "**BLOCK**" in out and "Prompt Injection" in out and "nothing" in out


def test_unprotected_is_admin_only(monkeypatch):
    def handler(request):
        raise AssertionError("must not be called")

    body = {"model": "homegrown_pipe.hr-unprotected", "messages": [{"role": "user", "content": "hi"}]}
    assert "administrators" in _run(pipe_mod.Pipe(), body, {"role": "user"}, handler, monkeypatch)


def test_module_not_started(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("down")

    body = {"model": "homegrown_pipe.hr-protected", "messages": [{"role": "user", "content": "hi"}]}
    assert "Start the module" in _run(pipe_mod.Pipe(), body, {"role": "admin"}, handler, monkeypatch)
