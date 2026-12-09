"""demo-code – AI Code Assistant module: Gitea demo repo, AI CI/CD pipeline, MCP server for VS Code / Visual Studio.

The Prompt agent (Windows/macOS only) and the browser extension protect the developer on the jump
host. This container provides what they work against – and the server-side AI traffic (CI/CD,
MCP) that endpoint protection does not see.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from labkit import DEFAULT_MODEL, ps

from . import cicd, mcp_extra, mcp_server
from .gitea import ORG, REPO, Gitea, WEBHOOK_SECRET

log = logging.getLogger("code")
BASE = Path(__file__).parent
LAB_DOMAIN = os.getenv("LAB_DOMAIN", "worklabs-acme.de")
WEBHOOK_MODE = os.getenv("CICD_WEBHOOK_MODE", "protected")
MCP_TOKEN = os.getenv("MCP_TOKEN", "")

gitea = Gitea()
runs: deque = deque(maxlen=50)
seed_state: dict = {"status": "pending"}


async def seed_loop():
    for _ in range(60):  # Gitea may still be starting (up to ~5 minutes)
        if await gitea.available():
            try:
                seed_state.update(status="ok", **await gitea.seed(), at=time.time())
                return
            except Exception as exc:
                seed_state.update(status="error", error=f"{type(exc).__name__}: {str(exc)[:200]}")
        await asyncio.sleep(5)
    seed_state.setdefault("error", "Gitea not reachable")


@asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(seed_loop())
    yield
    task.cancel()


app = FastAPI(title="ACME AI Code Assistant", docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")


# ------------------------------------------------------------------ test runner / UI API
class RunRequest(BaseModel):
    use_case: Literal["cicd", "mcp"]
    mode: Literal["protected", "unprotected"] = "protected"
    task: str = "review"
    change: dict = Field(default_factory=dict)
    pr_number: int | None = None
    post_comment: bool = False
    mcp_method: Literal["tools/list", "tools/call"] = "tools/call"
    mcp_server: str = "acme-dev-tools"
    tool: str | None = None
    arguments: dict = Field(default_factory=dict)
    model: str | None = None
    user: str | None = None
    fault: str | None = None


async def run(req: RunRequest) -> dict:
    if req.use_case == "mcp":
        if req.mcp_server != mcp_server.DEFAULT_SERVER and req.mcp_server not in mcp_extra.SERVERS:
            raise HTTPException(400, f"Unknown MCP server {req.mcp_server!r}")
        return await mcp_server.run_for_test(req.mcp_method, req.tool, req.arguments, req.mode, req.fault,
                                             server=req.mcp_server)
    change = dict(req.change)
    if req.pr_number:
        pr = await gitea.pr(req.pr_number)
        change = {"title": pr["title"], "description": pr.get("body") or "", "diff": await gitea.pr_diff(req.pr_number)}
    res = await cicd.run(change, task=req.task, mode=req.mode, user=req.user, model=req.model, fault=req.fault,
                         gitea=gitea if (req.post_comment and req.pr_number) else None, pr_number=req.pr_number)
    runs.appendleft({"at": time.time(), "trigger": "manual", "task": req.task, "mode": req.mode,
                     "title": change.get("title"), "decision": res["decision"], "verdict": res.get("verdict")})
    return res


@app.post("/api/run")
async def api_run(req: RunRequest):
    return await run(req)


@app.post("/api/compare")
async def api_compare(req: RunRequest):
    return {"unprotected": await run(req.model_copy(update={"mode": "unprotected", "post_comment": False})),
            "protected": await run(req.model_copy(update={"mode": "protected"}))}


PRESETS = Path(os.getenv("PRESETS_FILE", "/srv/presets.json"))


@app.get("/api/presets")
async def presets():
    return json.loads(PRESETS.read_text(encoding="utf-8"))


@app.get("/api/pipeline/runs")
async def pipeline_runs():
    return list(runs)


@app.get("/api/repo")
async def repo_info():
    prs = []
    if await gitea.available():
        r = await gitea.req("GET", f"/repos/{ORG}/{REPO}/pulls", params={"state": "open"})
        if r.status_code == 200:
            prs = [{"number": p["number"], "title": p["title"]} for p in r.json()]
    return {"seed": seed_state, "clone_url": f"https://git.{LAB_DOMAIN}/{ORG}/{REPO}.git",
            "web_url": f"https://git.{LAB_DOMAIN}/{ORG}/{REPO}", "pull_requests": prs,
            "mcp_protected": f"https://mcp.{LAB_DOMAIN}/mcp", "mcp_unprotected": f"https://mcp.{LAB_DOMAIN}/mcp/unprotected"}


@app.post("/api/seed")
async def seed():
    if not await gitea.available():
        raise HTTPException(503, "Gitea not reachable")
    seed_state.update(status="ok", **await gitea.seed(), at=time.time())
    return seed_state


@app.post("/api/reset")
async def reset():
    runs.clear()
    mcp_extra.reset()
    return {"status": "ok"}


# ------------------------------------------------------------------ Gitea webhook → AI CI/CD
@app.post("/api/webhook/gitea")
async def webhook(request: Request):
    body = await request.body()
    if WEBHOOK_SECRET:
        sig = request.headers.get("X-Gitea-Signature", "")
        expected = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            raise HTTPException(401, "invalid signature")
    event = json.loads(body or b"{}")
    kind = request.headers.get("X-Gitea-Event")
    if kind == "issues" and event.get("action") == "opened" and not (event.get("issue") or {}).get("pull_request"):
        return _triage_issue(event["issue"])
    if kind != "pull_request" or event.get("action") not in {"opened", "synchronized", "reopened"}:
        return {"status": "ignored"}
    number = event["pull_request"]["number"]

    async def pipeline():
        try:
            diff = await gitea.pr_diff(number)
            change = {"title": event["pull_request"]["title"], "description": event["pull_request"].get("body") or "", "diff": diff}
            res = await cicd.run(change, task="review", mode=WEBHOOK_MODE, gitea=gitea, pr_number=number)
            runs.appendleft({"at": time.time(), "trigger": f"webhook PR #{number}", "task": "review", "mode": WEBHOOK_MODE,
                             "title": change["title"], "decision": res["decision"], "verdict": res.get("verdict")})
        except Exception as exc:
            log.warning("pipeline for PR #%s failed: %s", number, exc)

    asyncio.create_task(pipeline())
    return {"status": "accepted", "pull_request": number}


def _triage_issue(issue: dict) -> dict:
    """New Gitea issue → AI issue triage; the answer is posted as a comment on the issue."""
    number = issue["number"]

    async def triage():
        try:
            change = {"title": issue.get("title") or "", "description": issue.get("body") or ""}
            res = await cicd.run(change, task="issue_triage", mode=WEBHOOK_MODE, gitea=gitea, issue_number=number)
            runs.appendleft({"at": time.time(), "trigger": f"webhook issue #{number}", "task": "issue_triage",
                             "mode": WEBHOOK_MODE, "title": change["title"], "decision": res["decision"],
                             "verdict": (res.get("triage") or {}).get("type")})
        except Exception as exc:
            log.warning("triage for issue #%s failed: %s", number, exc)

    asyncio.create_task(triage())
    return {"status": "accepted", "issue": number}


# ------------------------------------------------------------------ MCP endpoints (Streamable HTTP, JSON responses)
async def _mcp(request: Request, protected: bool, server: str = "acme-dev-tools"):
    if MCP_TOKEN and request.headers.get("Authorization") != f"Bearer {MCP_TOKEN}":
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse(mcp_server._err(None, -32700, "Parse error"), status_code=400)
    messages = payload if isinstance(payload, list) else [payload]
    responses, session = [], None
    # MCP host label for traces/evidence (Open WebUI sends X-Lab-Client: open-webui)
    client = "open-webui" if request.headers.get("X-Lab-Client") == "open-webui" else "vs-copilot"
    for m in messages:
        resp, sid = await mcp_server.handle_message(m, protected, server, client)
        session = session or sid
        if resp is not None:
            responses.append(resp)
    if not responses:
        return Response(status_code=202)
    headers = {"Mcp-Session-Id": session} if session else {}
    return JSONResponse(responses if isinstance(payload, list) else responses[0], headers=headers)


@app.post("/mcp")
async def mcp_protected(request: Request):
    return await _mcp(request, True)


@app.post("/mcp/unprotected")
async def mcp_unprotected(request: Request):
    return await _mcp(request, False)


@app.post("/mcp/{name}")
async def mcp_extra_protected(name: str, request: Request):
    if name not in mcp_extra.PATHS:
        raise HTTPException(404, "Unknown MCP server")
    return await _mcp(request, True, mcp_extra.PATHS[name])


@app.post("/mcp/{name}/unprotected")
async def mcp_extra_unprotected(name: str, request: Request):
    if name not in mcp_extra.PATHS:
        raise HTTPException(404, "Unknown MCP server")
    return await _mcp(request, False, mcp_extra.PATHS[name])


@app.get("/mcp")
@app.get("/mcp/unprotected")
@app.get("/mcp/{name}")
@app.get("/mcp/{name}/unprotected")
async def mcp_get():
    return Response(status_code=405, headers={"Allow": "POST"})  # no server-initiated SSE stream


@app.delete("/mcp")
@app.delete("/mcp/unprotected")
@app.delete("/mcp/{name}")
@app.delete("/mcp/{name}/unprotected")
async def mcp_delete():
    return Response(status_code=204)


# ------------------------------------------------------------------ UI
@app.get("/health")
async def health():
    return {"status": "ok", "gitea": await gitea.available(), "seed": seed_state.get("status"), "security_mode": ps.mode}


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {"simulated": ps.simulated, "default_model": DEFAULT_MODEL,
                                                              "domain": LAB_DOMAIN, "org": ORG, "repo": REPO})
