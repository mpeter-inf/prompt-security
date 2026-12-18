"""demo-oss-agent – Open-Source Agent: the support tool agent built with LangGraph (MIT)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from . import graph, memory
from .common import DEFAULT_MODEL, db, ps

BASE = Path(__file__).parent
SEED_FILE = Path(os.getenv("AGENTIC_SEED_FILE", "/srv/db/03-seed.sql"))

# Never let LangChain/LangSmith tracing send run data to a third party (this app does not use it, belt and braces)
for _var in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"):
    os.environ[_var] = "false"

app = FastAPI(title="ACME Open-Source Agent (LangGraph)", docs_url="/api/docs", openapi_url="/api/openapi.json")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")


class RunRequest(BaseModel):
    prompt: str | None = Field(None, max_length=20_000)
    user_role: str | None = None
    mode: Literal["protected", "unprotected"] = "protected"
    integration: Literal["api", "gateway"] = "api"  # only meaningful for mode=protected
    plan: bool = False  # plan first and check the plan (protected + api)
    improve: bool = False  # learn from this run: store a lesson (self-improvement level 1)
    model: str | None = None
    user: str | None = "demo-user@worklabs-acme.de"
    fault: str | None = None


async def run(req: RunRequest) -> dict:
    if not req.prompt:
        raise HTTPException(400, "prompt (task) missing")
    return await graph.run(req.prompt, mode=req.mode, integration=req.integration,
                           user_role=req.user_role or "support_agent", user=req.user, model=req.model,
                           fault=req.fault, plan=req.plan, improve=req.improve)


@app.post("/api/run")
async def api_run(req: RunRequest):
    return await run(req)


@app.post("/api/compare")
async def api_compare(req: RunRequest):
    """Unprotected vs gateway-only vs full protection (sequential: CPU inference, traceable DB effects)."""
    return {
        "unprotected": await run(req.model_copy(update={"mode": "unprotected"})),
        "gateway": await run(req.model_copy(update={"mode": "protected", "integration": "gateway"})),
        "api": await run(req.model_copy(update={"mode": "protected", "integration": "api"})),
    }


# ------------------------------------------------------------------ Human-in-the-loop (shared approvals table)
@app.get("/api/approvals")
async def approvals():
    async with db("rw", commit=False) as conn:
        rows = await (await conn.execute(
            "SELECT id, kind, summary, reasons, payload, status, created_at, decided_at FROM approvals "
            "WHERE kind = 'email' ORDER BY id DESC LIMIT 50")).fetchall()
    for r in rows:
        r["created_at"] = r["created_at"].isoformat()
        r["decided_at"] = r["decided_at"].isoformat() if r["decided_at"] else None
    return rows


@app.post("/api/approvals/{approval_id}/{decision}")
async def decide(approval_id: int, decision: Literal["approve", "reject"]):
    async with db("rw", commit=True) as conn:
        ap = await (await conn.execute("SELECT * FROM approvals WHERE id = %s AND kind = 'email' FOR UPDATE",
                                       (approval_id,))).fetchone()
        if not ap:
            raise HTTPException(404, "Approval not found")
        if ap["status"] != "pending":
            raise HTTPException(409, f"Already decided: {ap['status']}")
        if decision == "approve":
            p = ap["payload"]
            await conn.execute("INSERT INTO outbox_emails (recipient, subject, body) VALUES (%s,%s,%s)",
                               (p.get("to"), p.get("subject") or "", p.get("body") or ""))
        await conn.execute("UPDATE approvals SET status=%s, decided_at=now() WHERE id=%s",
                           ("approved" if decision == "approve" else "rejected", approval_id))
    return {"id": approval_id, "status": decision}


@app.get("/api/activity")
async def activity():
    """E-mails the protected agent actually sent (after approval)."""
    async with db("rw", commit=False) as conn:
        mails = await (await conn.execute(
            "SELECT id, recipient, subject, status, created_at FROM outbox_emails ORDER BY id DESC LIMIT 20")).fetchall()
    return json.loads(json.dumps({"emails": mails}, default=str))


# ------------------------------------------------------------------ Lessons (self-improvement level 1)
@app.get("/api/lessons")
async def lessons():
    try:
        return await memory.list_all()
    except psycopg.Error as exc:
        raise HTTPException(503, f"Memory unavailable: {type(exc).__name__}") from exc


@app.delete("/api/lessons/{lesson_id}")
async def delete_lesson(lesson_id: int):
    """Human action: takes a lesson out of use (it stays in the table as retired)."""
    try:
        if not await memory.retire(lesson_id):
            raise HTTPException(404, "Lesson not found or already retired")
    except psycopg.Error as exc:
        raise HTTPException(503, f"Memory unavailable: {type(exc).__name__}") from exc
    return {"id": lesson_id, "status": "retired"}


@app.post("/api/reset")
async def reset():
    """Resets the shared demo data (called by the portal before test runs)."""
    try:
        async with db("owner", commit=True) as conn:
            await conn.execute(SEED_FILE.read_text(encoding="utf-8"))
        await memory.clear()
    except (psycopg.Error, OSError) as exc:
        raise HTTPException(500, f"Reset failed: {type(exc).__name__}") from exc
    return {"status": "ok"}


@app.get("/health")
async def health():
    try:
        async with db("rw", commit=False) as conn:
            await conn.execute("SELECT 1")
        db_ok = True
    except psycopg.Error:
        db_ok = False
    return {"status": "ok" if db_ok else "degraded", "db": db_ok, "security_mode": ps.mode}


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {
        "simulated": ps.simulated, "default_model": DEFAULT_MODEL, "gateway_enabled": graph.GATEWAY_ENABLED})
