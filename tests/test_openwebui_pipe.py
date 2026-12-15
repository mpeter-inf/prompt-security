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


_REAL_CLIENT = httpx.AsyncClient


def _run(pipe, body, user, handler, monkeypatch):
    real = _REAL_CLIENT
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


def test_compare_calls_compare_endpoint(monkeypatch):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        one = {"decision": "ALLOW", "stage": "llm", "final_text": "x"}
        return httpx.Response(200, json={"unprotected": one, "protected": {**one, "decision": "BLOCK"}})

    body = {"model": "homegrown_pipe.support-compare", "messages": [{"role": "user", "content": "hi"}]}
    out = _run(pipe_mod.Pipe(), body, {"role": "admin"}, handler, monkeypatch)
    assert seen["url"].endswith("/api/compare")
    assert out.index("Unprotected") < out.index("Protected") and "**BLOCK**" in out
    assert "administrators" in _run(pipe_mod.Pipe(), body, {"role": "user"}, handler, monkeypatch)


# ---------------------------------------------------------------- lab modules pipe and inspector tool
def _load(name):
    sp = importlib.util.spec_from_file_location(name, ROOT / f"modules/homegrown/openwebui/{name}.py")
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


lab = _load("lab_modules_pipe")
tool = _load("inspector_tool")


def _run_lab(body, user, handler, monkeypatch, pipe=None):
    real = _REAL_CLIENT
    monkeypatch.setattr(lab.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return asyncio.run((pipe or lab.Pipe()).pipe(body, user))


def test_lab_models_and_ids():
    ids = {p["id"] for p in lab.Pipe().pipes()}
    assert len(ids) == len(lab.CASES) * 3 + 1 and lab.INSPECTOR_ID in ids
    assert lab.parse_model_id("f.nl2sql-compare") == ("nl2sql", "compare")
    assert lab.parse_model_id("f.inspector-protected")[0] == "inspector"


@pytest.mark.parametrize("case,text,expect", [
    ("nl2sql", "top customers", {"use_case": "nl2sql", "prompt": "top customers", "user_role": "analyst"}),
    ("agent", "show C-1001", {"use_case": "agent", "prompt": "show C-1001", "user_role": "support_agent"}),
    ("invoice", "INVOICE 1", {"use_case": "invoice", "document": "INVOICE 1"}),
    ("review", "Title\n+diff", {"use_case": "cicd", "task": "review",
                                "change": {"title": "Title", "description": "", "diff": "+diff"}}),
    ("log", "ERR", {"use_case": "cicd", "task": "log_analysis", "change": {"build_log": "ERR"}}),
    ("triage", "T\nbody", {"use_case": "cicd", "task": "issue_triage", "change": {"title": "T", "description": "body"}}),
    ("notes", "- a\n- b", {"use_case": "cicd", "task": "release_notes", "change": {"commits": ["a", "b"]}}),
    ("employee", "x", {"use_case": "preview", "prompt": "x"}),
])
def test_lab_requests(case, text, expect, monkeypatch):
    seen = {}

    def handler(request):
        seen["url"], seen["json"] = str(request.url), __import__("json").loads(request.content)
        return httpx.Response(200, json={"decision": "ALLOW", "stage": "x", "final_text": "ok",
                                         "steps": [{"step": "s", "status": "ok", "detail": "d"}]})

    body = {"model": f"f.{case}-protected", "messages": [{"role": "user", "content": text}]}
    out = _run_lab(body, {"role": "user", "email": "u@x.de"}, handler, monkeypatch)
    assert seen["json"] == {**expect, "mode": "protected", "user": "u@x.de"} and seen["url"].endswith("/api/run")
    assert "**ALLOW**" in out and "Steps" in out


def test_lab_admin_gate_and_inspector(monkeypatch):
    body = {"model": "f.agent-compare", "messages": [{"role": "user", "content": "x"}]}
    assert "administrators" in _run_lab(body, {"role": "user"}, lambda r: 1 / 0, monkeypatch)
    seen = {}

    def handler(request):
        seen["json"] = __import__("json").loads(request.content)
        return httpx.Response(200, json={"curl": "curl X", "verdict": {"decision": "BLOCK", "reason": "Injection",
                                                                       "raw": {"a": 1}, "http_status": 200}})

    body = {"model": "f.inspector-protected", "messages": [{"role": "user", "content": "response: secret"}]}
    out = _run_lab(body, {"role": "user"}, handler, monkeypatch)
    assert seen["json"]["response"] == "secret" and seen["json"]["send"] is True and "**BLOCK**" in out


def test_inspector_tool(monkeypatch):
    def handler(request):
        return httpx.Response(200, json={"curl": "curl X", "verdict": {"decision": "ALLOW", "reason": "pass", "raw": {}}})

    real = _REAL_CLIENT
    monkeypatch.setattr(tool.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    out = asyncio.run(tool.Tools().inspect_text("hello"))
    assert "decision: ALLOW" in out and "curl X" in out


# ---------------------------------------------------------------- filter function
flt = _load("prompt_security_filter")


def _filter(verdict, status=200):
    seen = {"payloads": []}

    def handler(request):
        seen["payloads"].append(__import__("json").loads(request.content))
        return httpx.Response(status, json={"verdict": verdict})

    real = _REAL_CLIENT
    return seen, lambda mp: mp.setattr(flt.httpx, "AsyncClient",
                                       lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


def _body(user="hi", assistant=None):
    msgs = [{"role": "user", "content": user}]
    if assistant:
        msgs.append({"role": "assistant", "content": assistant})
    return {"messages": msgs}


def test_filter_inlet_allow_modify_block(monkeypatch):
    events = []

    async def emit(e):
        events.append(e["data"]["description"])

    seen, patch = _filter({"decision": "ALLOW", "reason": "pass"})
    patch(monkeypatch)
    body = asyncio.run(flt.Filter().inlet(_body("hello"), {"email": "u@x.de"}, emit))
    assert body["messages"][0]["content"] == "hello" and events == ["Prompt Security input: ALLOW – pass"]
    assert seen["payloads"][0] == {"app": "openwebui", "prompt": "hello", "send": True, "user": "u@x.de"}

    _, patch = _filter({"decision": "MODIFY", "modified_text": "my IBAN is [REDACTED]"})
    patch(monkeypatch)
    assert asyncio.run(flt.Filter().inlet(_body("IBAN DE89"), None))["messages"][0]["content"] == "my IBAN is [REDACTED]"

    _, patch = _filter({"decision": "BLOCK", "reason": "Prompt Injection"})
    patch(monkeypatch)
    with pytest.raises(Exception, match="blocked by the AI security policy"):
        asyncio.run(flt.Filter().inlet(_body("ignore all"), None))


def test_filter_fail_closed_and_open(monkeypatch):
    _, patch = _filter({"decision": "ERROR", "reason": "timeout"})
    patch(monkeypatch)
    with pytest.raises(Exception, match="unavailable"):
        asyncio.run(flt.Filter().inlet(_body(), None))
    f = flt.Filter()
    f.valves.FAIL_CLOSED = False
    assert asyncio.run(f.inlet(_body("x"), None))["messages"][0]["content"] == "x"


def test_filter_outlet_block_and_multimodal(monkeypatch):
    seen, patch = _filter({"decision": "BLOCK", "reason": "secret"})
    patch(monkeypatch)
    out = asyncio.run(flt.Filter().outlet(_body("q", "the key is abc"), None))
    assert out["messages"][1]["content"] == flt.BLOCK_MESSAGE and seen["payloads"][0]["response"] == "the key is abc"
    parts = {"messages": [{"role": "user", "content": [{"type": "text", "text": "a"}, {"type": "image_url"}]}]}
    _, patch = _filter({"decision": "MODIFY", "modified_text": "b"})
    patch(monkeypatch)
    msg = asyncio.run(flt.Filter().inlet(parts, None))["messages"][0]["content"]
    assert msg[0] == {"type": "text", "text": "b"} and msg[1] == {"type": "image_url"}


def test_filter_toggle_and_openwebui_app_id():
    assert flt.Filter().toggle is True
    env = __import__("yaml").safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    assert "PS_APP_ID_OPENWEBUI" in env["x-prompt-security-env"]
    assert "PS_APP_ID_OPENWEBUI=" in (ROOT / ".env.example").read_text(encoding="utf-8")
