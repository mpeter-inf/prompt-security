"""Lifecycle service: shared containers (demo-llmgw) survive stopping one of the modules using them."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

MODULES = """
modules:
  - id: code-assistant
    status: available
    containers: [demo-code-git, demo-code, demo-llmgw]
  - id: open-webui
    status: available
    containers: [demo-llmgw, demo-openwebui]
"""


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    (tmp_path / "modules.yaml").write_text(MODULES, encoding="utf-8")
    monkeypatch.setenv("MODULES_FILE", str(tmp_path / "modules.yaml"))
    monkeypatch.setenv("LIFECYCLE_TOKEN", "t")
    spec = importlib.util.spec_from_file_location("lifecycle_main", ROOT / "services/lifecycle/main.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["lifecycle_main"] = mod
    spec.loader.exec_module(mod)
    state = {"demo-code-git": "running", "demo-code": "running", "demo-llmgw": "running", "demo-openwebui": "running"}
    actions = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/containers/json":
            names = json.loads(request.url.params["filters"])["name"]
            return httpx.Response(200, json=[{"Names": [f"/{n}"], "State": state[n]} for n in names])
        _, _, name, action = request.url.path.split("/")
        actions.append((name, action))
        state[name] = "running" if action == "start" else "exited"
        return httpx.Response(204)

    real = httpx.AsyncClient
    monkeypatch.setattr(mod.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), base_url="http://docker", **kw))
    monkeypatch.setattr(mod, "DOCKER_API", "http://docker")
    return TestClient(mod.app), state, actions


def test_stop_keeps_gateway_while_other_module_runs(lab):
    client, state, actions = lab
    r = client.post("/modules/open-webui/stop", headers={"X-Lifecycle-Token": "t"}).json()
    assert r["results"]["demo-llmgw"].startswith("kept")
    assert state["demo-llmgw"] == "running" and state["demo-openwebui"] == "exited"
    mods = client.get("/modules", headers={"X-Lifecycle-Token": "t"}).json()
    assert mods["open-webui"]["state"] == "stopped" and mods["code-assistant"]["state"] == "running"
    # the last module using the gateway stops it
    client.post("/modules/code-assistant/stop", headers={"X-Lifecycle-Token": "t"})
    assert state["demo-llmgw"] == "exited"
