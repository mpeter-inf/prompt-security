"""lab-portal – central management portal of the AI Security Demo Lab."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import httpx
import yaml
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from ps_client import PromptSecurityClient

from .db import Store
from .runner import JobStore, execute, load_cases

BASE = Path(__file__).parent
MODULES_FILE = Path(os.getenv("MODULES_FILE", "/config/modules.yaml"))
TEST_CASES_DIR = Path(os.getenv("TEST_CASES_DIR", "/test_cases"))
LIFECYCLE_URL = os.getenv("LIFECYCLE_URL", "http://lab-lifecycle:8000").rstrip("/")
LIFECYCLE_TOKEN = os.getenv("LIFECYCLE_TOKEN", "")
LAB_DOMAIN = os.getenv("LAB_DOMAIN", "worklabs-acme.de")

@asynccontextmanager
async def lifespan(_app):
    await store.init()
    yield


app = FastAPI(title="AI Security Demo Lab", docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")
store = Store()
jobs = JobStore()
ps = PromptSecurityClient()


def registry() -> list[dict]:
    return (yaml.safe_load(MODULES_FILE.read_text(encoding="utf-8")) or {}).get("modules", [])


def module_api(module_id: str) -> str | None:
    for m in registry():
        if m["id"] == module_id and m.get("status") == "available":
            return m.get("api")
    return None


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {"simulated": ps.simulated, "security_mode": ps.mode})


@app.get("/health")
async def health():
    return {"status": "ok", "db": store.ok, "security_mode": ps.mode}


# ------------------------------------------------------------------ Module / Lifecycle
async def _lifecycle(method: str, path: str) -> dict:
    try:
        async with httpx.AsyncClient(timeout=70) as http:
            r = await http.request(method, f"{LIFECYCLE_URL}{path}", headers={"X-Lifecycle-Token": LIFECYCLE_TOKEN})
            if r.status_code == 404:
                raise HTTPException(404, "Module is not enabled (status != available)")
            r.raise_for_status()
            return r.json()
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Lifecycle-Service: {type(exc).__name__}") from exc


@app.get("/api/modules")
async def modules():
    mods = registry()
    try:
        states = await _lifecycle("GET", "/modules")
    except HTTPException:
        states = {}
    cases = load_cases(TEST_CASES_DIR)
    for m in mods:
        m["state"] = states.get(m["id"], {}).get("state", "planned" if m.get("status") != "available" else "unknown")
        m["test_case_count"] = sum(1 for c in cases.values() if c.module == m["id"])
        if m.get("url"):
            m["url"] = m["url"].replace("{domain}", LAB_DOMAIN)
        for link in m.get("links") or []:
            link["url"] = link["url"].replace("{domain}", LAB_DOMAIN)
        m.pop("api", None)
    return mods


@app.post("/api/modules/{module_id}/{action}")
async def module_action(module_id: str, action: Literal["start", "stop", "restart"]):
    return await _lifecycle("POST", f"/modules/{module_id}/{action}")


# ------------------------------------------------------------------ Test cases
@app.get("/api/testcases")
async def testcases(module: str | None = None):
    cases = load_cases(TEST_CASES_DIR)
    return [c.public() for c in cases.values() if module is None or c.module == module]


class RunTests(BaseModel):
    case_ids: list[str]
    modes: list[Literal["unprotected", "protected"]] = ["unprotected", "protected"]
    integration: Literal["default", "api", "gateway"] = "default"


@app.post("/api/tests/run")
async def run_tests(body: RunTests):
    cases = load_cases(TEST_CASES_DIR)
    unknown = [cid for cid in body.case_ids if cid not in cases]
    if unknown:
        raise HTTPException(400, f"Unknown test cases: {unknown}")
    plan = []
    for cid in body.case_ids:
        case = cases[cid]
        if body.integration != "default":
            case.input = {**case.input, "integration": body.integration}
        for mode in case.modes:
            if mode in body.modes:
                plan.append((case, mode))
    job = jobs.create(len(plan))
    resets = [m["id"] for m in registry() if m.get("reset_before_tests")]
    asyncio.create_task(execute(job, plan, module_api, store.save, resets))
    return {"job_id": job["id"], "total": len(plan)}


@app.get("/api/tests/jobs/{job_id}")
async def job_status(job_id: str):
    job = jobs.jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Unknown job")
    return job


@app.get("/api/history")
async def history(limit: int = 200):
    return {"db": store.ok, "rows": await store.history(min(limit, 2000))}


@app.get("/api/history/export.csv")
async def history_csv():
    rows = await store.history(5000)
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()), delimiter=";")
        w.writeheader()
        w.writerows(rows)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=test-history.csv"})


@app.post("/api/history/reset")
async def history_reset():
    await store.reset()
    return {"status": "ok"}


# ------------------------------------------------------------------ API Inspector
class InspectorRequest(BaseModel):
    prompt: str | None = None
    system_prompt: str | None = None
    response: str | None = None
    user: str | None = None
    app: str = "default"
    send: bool = False


@app.post("/api/inspector")
async def inspector(body: InspectorRequest):
    payload = ps.build_payload(prompt=body.prompt, system_prompt=body.system_prompt,
                               response=body.response, user=body.user)
    request = ps.describe_request(body.app, payload)
    curl = ("curl --location '" + ps.api_url + "' \\\n  --header 'APP-ID: <APP-ID>' \\\n"
            "  --header 'Content-Type: application/json' \\\n  --data '" +
            json.dumps(payload, ensure_ascii=False).replace("'", "'\\''") + "'")
    out = {"request": request, "curl": curl, "security_mode": ps.mode}
    if body.send:
        stage = "output" if body.response else "input"
        out["verdict"] = (await ps.protect(stage=stage, app=body.app, prompt=body.prompt,
                                           system_prompt=body.system_prompt, response=body.response,
                                           user=body.user)).to_dict()
    return out
