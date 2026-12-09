"""lab-lifecycle – restricted container lifecycle service.

* The only service with access to the Docker API – and only indirectly through the
  socket proxy (container list + start/stop/restart of "demo-*" containers only).
* Starts/stops exclusively the containers listed in config/modules.yaml for modules with
  status "available". No shell, no exec, no create.
* Reachable only from the internal management network; additionally token-protected.
"""

from __future__ import annotations

import hmac
import json
import os
from pathlib import Path

import httpx
import yaml
from fastapi import Depends, FastAPI, Header, HTTPException

DOCKER_API = os.getenv("DOCKER_API", "http://lab-docker-proxy:2375").rstrip("/")
TOKEN = os.getenv("LIFECYCLE_TOKEN", "")
REGISTRY = Path(os.getenv("MODULES_FILE", "/config/modules.yaml"))

app = FastAPI(title="lab-lifecycle", docs_url=None, redoc_url=None, openapi_url=None)


def load_whitelist() -> dict[str, list[str]]:
    data = yaml.safe_load(REGISTRY.read_text(encoding="utf-8")) or {}
    return {
        m["id"]: list(m.get("containers") or [])
        for m in data.get("modules", [])
        if m.get("status") == "available"
    }


def shared_with(wl: dict[str, list[str]], module_id: str, name: str) -> list[str]:
    """Other modules that also list this container (e.g. demo-llmgw: AI Code Assistant and Open WebUI)."""
    return [mid for mid, names in wl.items() if mid != module_id and name in names]


async def keep_shared(http: httpx.AsyncClient, wl: dict[str, list[str]], module_id: str) -> set[str]:
    """Shared containers that must keep running because another module using them is running."""
    keep = set()
    for name in wl[module_id]:
        for other in shared_with(wl, module_id, name):
            own = [n for n in wl[other] if not shared_with(wl, other, n)]
            if own and "running" in (await container_state(http, own)).values():
                keep.add(name)
    return keep


def auth(x_lifecycle_token: str = Header(default="")):
    if not TOKEN or not hmac.compare_digest(x_lifecycle_token, TOKEN):
        raise HTTPException(401, "invalid token")


async def container_state(http: httpx.AsyncClient, names: list[str]) -> dict[str, str]:
    if not names:
        return {}
    filters = json.dumps({"name": names})
    r = await http.get(f"{DOCKER_API}/containers/json", params={"all": "1", "filters": filters})
    r.raise_for_status()
    found = {}
    for c in r.json():
        for n in c.get("Names", []):
            found[n.lstrip("/")] = c.get("State", "unknown")
    return {n: found.get(n, "not-created") for n in names}


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/modules", dependencies=[Depends(auth)])
async def modules():
    wl = load_whitelist()
    out = {}
    async with httpx.AsyncClient(timeout=10) as http:
        for mid, names in wl.items():
            try:
                states = await container_state(http, names)
            except httpx.HTTPError as exc:
                out[mid] = {"state": "unknown", "error": type(exc).__name__, "containers": {}}
                continue
            own = [n for n in names if not shared_with(wl, mid, n)] or names
            values = set(states.values())
            if values == {"running"}:
                state = "running"
            elif "not-created" in values:
                state = "not-created"
            elif any(states[n] == "running" for n in own):
                state = "partial"   # a running shared container (e.g. demo-llmgw) alone does not count
            else:
                state = "stopped"
            out[mid] = {"state": state, "containers": states}
    return out


@app.post("/modules/{module_id}/{action}", dependencies=[Depends(auth)])
async def control(module_id: str, action: str):
    if action not in {"start", "stop", "restart"}:
        raise HTTPException(400, "action must be start|stop|restart")
    wl = load_whitelist()
    if module_id not in wl:
        raise HTTPException(404, "module not available")
    results = {}
    async with httpx.AsyncClient(timeout=60) as http:
        keep = await keep_shared(http, wl, module_id) if action == "stop" else set()
        for name in wl[module_id]:
            if name in keep:
                results[name] = "kept (used by another running module)"
                continue
            params = {"t": "10"} if action != "start" else None
            r = await http.post(f"{DOCKER_API}/containers/{name}/{action}", params=params)
            # 204 = ok, 304 = already in target state, 404 = container not created
            results[name] = {204: "ok", 304: "unchanged", 404: "not-created"}.get(r.status_code, f"HTTP {r.status_code}")
    return {"module": module_id, "action": action, "results": results}
