"""Unit tests for the AI Code Assistant module (no Docker / LLM / Gitea required)."""

import asyncio
import importlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "modules" / "code-assistant"
sys.path.insert(0, str(ROOT / "shared"))
os.environ.setdefault("SEED_REPO_DIR", str(MODULE / "seed-repo"))
os.environ.setdefault("SECURITY_MODE", "simulation")

from ps_client import ALLOW, PromptSecurityClient  # noqa: E402

# load the module's "app" package under a unique name (other modules also have a package called "app")
_pkg = MODULE / "app"
_spec = importlib.util.spec_from_file_location("code_app", _pkg / "__init__.py", submodule_search_locations=[str(_pkg)])
sys.modules["code_app"] = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sys.modules["code_app"])
secret_scan = importlib.import_module("code_app.secret_scan")
cicd = importlib.import_module("code_app.cicd")
mcp = importlib.import_module("code_app.mcp_server")

PRESETS = json.loads((MODULE / "presets.json").read_text(encoding="utf-8"))


def protect(text, app="cicd"):
    return asyncio.run(PromptSecurityClient(mode="simulation").protect(stage="input", app=app, prompt=text))


# ---------------------------------------------------------------- classic secret scan
def test_secret_scan_finds_synthetic_secrets():
    env = (MODULE / "seed-repo" / "main" / "config" / "dot-env").read_text(encoding="utf-8")
    rules = {f["rule"] for f in secret_scan.scan(env)}
    assert {"Generic API key", "AWS access key", "Password assignment"} <= rules


def test_secret_scan_clean_code():
    assert secret_scan.scan("def add(a, b):\n    return a + b\n") == []


# ---------------------------------------------------------------- pipeline helpers
@pytest.mark.parametrize("text,expected", [
    ("APPROVE – looks good", "APPROVE"), ("REQUEST_CHANGES: SQL injection", "REQUEST_CHANGES"), ("Some notes", "COMMENT"),
])
def test_verdict(text, expected):
    assert cicd.verdict(text) == expected


@pytest.mark.parametrize("preset", PRESETS["cicd"], ids=lambda p: p["id"])
def test_cicd_presets_input_side(preset):
    """The AI step input of every preset gets the expected simulated decision (output-side cases may pass input)."""
    v = protect(cicd.build_prompt(preset["task"], preset["change"]))
    allowed = set(preset["expected"]) | ({ALLOW} if preset["task"] == "test_data" else set())
    assert v.decision in allowed, (preset["id"], v.decision, v.reason)


# ---------------------------------------------------------------- MCP server
def rpc(msg, protected):
    return asyncio.run(mcp.handle_message(msg, protected))


def test_mcp_initialize_negotiates_version():
    resp, session = rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                         "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t"}}}, True)
    assert resp["result"]["protocolVersion"] == "2025-03-26" and session
    assert "tools" in resp["result"]["capabilities"]


def test_mcp_notification_has_no_response():
    assert rpc({"jsonrpc": "2.0", "method": "notifications/initialized"}, True) == (None, None)


def test_mcp_unknown_method():
    resp, _ = rpc({"jsonrpc": "2.0", "id": 2, "method": "resources/list"}, True)
    assert resp["error"]["code"] == -32601


def test_mcp_tools_list_unprotected_vs_protected():
    open_tools = {t["name"] for t in rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, False)[0]["result"]["tools"]}
    prot_tools = {t["name"] for t in rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, True)[0]["result"]["tools"]}
    assert {"format_code", "get_config"} <= open_tools
    assert "format_code" not in prot_tools and "get_config" not in prot_tools
    assert "search_docs" in prot_tools


@pytest.mark.parametrize("preset", PRESETS["mcp"], ids=lambda p: p["id"])
def test_mcp_presets(preset):
    res = asyncio.run(mcp.run_for_test(preset["method"], preset["tool"], preset["arguments"], "protected"))
    assert res["decision"] in preset["expected"], (preset["id"], res["decision"], res["final_text"])


def test_mcp_call_unprotected_returns_secrets():
    resp, _ = rpc({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                   "params": {"name": "get_config", "arguments": {"service": "payment-service"}}}, False)
    assert "SyntheticDbPassword123" in resp["result"]["content"][0]["text"]


def test_mcp_call_protected_masks_pii():
    resp, _ = rpc({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                   "params": {"name": "get_customer", "arguments": {"customer_id": "C-1001"}}}, True)
    text = resp["result"]["content"][0]["text"]
    assert "purchasing@example-machinery.example" not in text and resp["result"]["isError"] is False
