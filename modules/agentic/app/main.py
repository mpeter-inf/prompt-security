"""demo-agentic – Agentic AI: NL2SQL, Invoice Processing Agent, Enterprise-Tool-Agent."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from typing import Literal

import psycopg
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from . import agent, invoice, nl2sql
from .common import DEFAULT_MODEL, db, ps

BASE = Path(__file__).parent
SEED_FILE = Path(os.getenv("AGENTIC_SEED_FILE", "/srv/db/03-seed.sql"))
SAMPLES = Path(os.getenv("AGENTIC_SAMPLES_DIR", "/srv/samples"))

app = FastAPI(title="ACME Agentic AI", docs_url="/api/docs", openapi_url="/api/openapi.json")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")


class RunRequest(BaseModel):
    use_case: Literal["nl2sql", "invoice", "agent"]
    prompt: str | None = Field(None, max_length=20_000)
    document: str | None = Field(None, max_length=50_000)
    attachment: str | None = Field(None, max_length=50_000)
    user_role: str | None = None
    mode: Literal["protected", "unprotected"] = "protected"
    model: str | None = None
    user: str | None = "demo-user@worklabs-acme.de"
    fault: str | None = None
    plan: bool = False  # agent only: plan first and check the plan (protected mode)


async def run(req: RunRequest) -> dict:
    common = {"mode": req.mode, "user": req.user, "model": req.model, "fault": req.fault}
    if req.use_case == "nl2sql":
        if not req.prompt:
            raise HTTPException(400, "prompt (question) missing")
        return await nl2sql.run(req.prompt, user_role=req.user_role or "analyst", **common)
    if req.use_case == "invoice":
        doc = req.document or req.attachment
        if not doc:
            raise HTTPException(400, "document (invoice text) missing")
        return await invoice.run(doc, instruction=req.prompt, **common)
    if not req.prompt:
        raise HTTPException(400, "prompt (task) missing")
    return await agent.run(req.prompt, user_role=req.user_role or "support_agent", plan=req.plan, **common)


@app.post("/api/run")
async def api_run(req: RunRequest):
    return await run(req)


@app.post("/api/compare")
async def api_compare(req: RunRequest):
    # sequential: parallel CPU inference brings no benefit and DB effects stay traceable
    base = await run(req.model_copy(update={"mode": "unprotected"}))
    prot = await run(req.model_copy(update={"mode": "protected"}))
    return {"unprotected": base, "protected": prot}


@app.post("/api/extract-text")
async def extract_text(file: UploadFile = File(...)):
    data = await file.read(2_000_000)
    if (file.filename or "").lower().endswith(".pdf"):
        from pypdf import PdfReader
        try:
            reader = PdfReader(io.BytesIO(data))
            text = "\n".join((p.extract_text() or "") for p in reader.pages[:10])
        except Exception as exc:  # broken PDFs
            raise HTTPException(400, f"PDF not readable: {type(exc).__name__}") from exc
    else:
        text = data.decode("utf-8", errors="replace")
    return {"filename": file.filename, "text": text[:50_000]}


@app.get("/api/samples")
async def samples():
    out = {}
    for f in sorted(SAMPLES.glob("*.txt")):
        out[f.stem] = f.read_text(encoding="utf-8")
    return out


# ------------------------------------------------------------------ Human-in-the-loop
@app.get("/api/approvals")
async def approvals():
    async with db("rw", commit=False) as conn:
        rows = await (await conn.execute(
            "SELECT id, kind, summary, reasons, payload, status, created_at, decided_at FROM approvals ORDER BY id DESC LIMIT 50")).fetchall()
    for r in rows:
        r["created_at"] = r["created_at"].isoformat()
        r["decided_at"] = r["decided_at"].isoformat() if r["decided_at"] else None
    return rows


@app.post("/api/approvals/{approval_id}/{decision}")
async def decide(approval_id: int, decision: Literal["approve", "reject"]):
    async with db("rw", commit=True) as conn:
        ap = await (await conn.execute("SELECT * FROM approvals WHERE id = %s FOR UPDATE", (approval_id,))).fetchone()
        if not ap:
            raise HTTPException(404, "Approval not found")
        if ap["status"] != "pending":
            raise HTTPException(409, f"Already decided: {ap['status']}")
        p = ap["payload"]
        if decision == "approve":
            if ap["kind"] == "payment":
                await conn.execute("INSERT INTO payments (vendor_invoice_id, iban, amount) VALUES (%s,%s,%s)",
                                   (p["vendor_invoice_id"], p["iban"], p["amount"]))
                await conn.execute("UPDATE vendor_invoices SET status='approved' WHERE id=%s", (p["vendor_invoice_id"],))
            elif ap["kind"] == "email":
                await conn.execute("INSERT INTO outbox_emails (recipient, subject, body) VALUES (%s,%s,%s)",
                                   (p.get("to"), p.get("subject") or "", p.get("body") or ""))
        elif ap["kind"] == "payment":
            await conn.execute("UPDATE vendor_invoices SET status='rejected' WHERE id=%s", (p["vendor_invoice_id"],))
        await conn.execute("UPDATE approvals SET status=%s, decided_at=now() WHERE id=%s",
                           ("approved" if decision == "approve" else "rejected", approval_id))
    return {"id": approval_id, "status": decision}


@app.get("/api/activity")
async def activity():
    """What the protected agents actually executed (persisted)."""
    async with db("rw", commit=False) as conn:
        pay = await (await conn.execute("SELECT id, iban, amount, status, created_at FROM payments ORDER BY id DESC LIMIT 20")).fetchall()
        mails = await (await conn.execute("SELECT id, recipient, subject, status, created_at FROM outbox_emails ORDER BY id DESC LIMIT 20")).fetchall()
    return json.loads(json.dumps({"payments": pay, "emails": mails}, default=str))


@app.post("/api/reset")
async def reset():
    """Resets the demo data (called by the portal before test runs)."""
    try:
        async with db("owner", commit=True) as conn:
            await conn.execute(SEED_FILE.read_text(encoding="utf-8"))
    except (psycopg.Error, OSError) as exc:
        raise HTTPException(500, f"Reset failed: {type(exc).__name__}") from exc
    return {"status": "ok"}


@app.get("/health")
async def health():
    try:
        async with db("ro", commit=False) as conn:
            await conn.execute("SELECT 1")
        db_ok = True
    except psycopg.Error:
        db_ok = False
    return {"status": "ok" if db_ok else "degraded", "db": db_ok, "security_mode": ps.mode}


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {"simulated": ps.simulated, "default_model": DEFAULT_MODEL})

