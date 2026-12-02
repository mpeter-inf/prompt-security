"""demo-employees – ACME intranet for testing the Prompt Security browser extension.

The browser extension runs on the jump host and protects employees on public AI services
(ChatGPT, Gemini, Claude, Copilot …). That cannot be driven from a container, so this module:

  * provides synthetic company documents to paste / upload (intranet)
  * provides test cards with steps, copy buttons and the expected extension behaviour
  * offers a "policy preview": the same content checked via the Prompt Security API (APP-ID employees).
    This makes the cards runnable by the portal test runner. It approximates – but is not – the
    extension's own policy decision.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from labkit import ALLOW, Guard, Stop, Trace, ps

BASE = Path(__file__).parent
DOCS = Path(os.getenv("DOCUMENTS_DIR", "/srv/documents"))
CARDS_FILE = Path(os.getenv("CARDS_FILE", "/srv/cards.json"))
APP = "employees"

app = FastAPI(title="ACME Intranet", docs_url="/api/docs", openapi_url="/api/openapi.json")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")


def catalog() -> dict:
    return json.loads(CARDS_FILE.read_text(encoding="utf-8"))


def card(card_id: str) -> dict:
    for c in catalog()["cards"]:
        if c["id"] == card_id:
            return c
    raise HTTPException(404, f"Unknown card {card_id}")


def document_text(name: str) -> str:
    allowed = {p.name for p in DOCS.iterdir() if p.is_file()}
    if name not in allowed:  # allowlist – no path traversal
        raise HTTPException(404, "Unknown document")
    return (DOCS / name).read_text(encoding="utf-8")


def card_content(c: dict) -> str:
    """What the employee would send to the AI service for this card."""
    if c.get("prompt_from_document"):
        return c.get("prompt_prefix", "") + document_text(c["document"])
    if c.get("action") == "upload" and c.get("document"):
        return f"{c['prompt']}\n\n--- {c['document']} ---\n{document_text(c['document'])}"
    return c.get("prompt", "")


# ------------------------------------------------------------------ policy preview (portal test runner)
class RunRequest(BaseModel):
    use_case: Literal["preview"] = "preview"
    card: str | None = None
    prompt: str | None = Field(None, max_length=50_000)
    mode: Literal["protected", "unprotected"] = "protected"
    user: str | None = "employee@acme.example.com"
    fault: str | None = None


@app.post("/api/run")
async def run(req: RunRequest):
    content = card_content(card(req.card)) if req.card else (req.prompt or "")
    if not content:
        raise HTTPException(400, "card or prompt required")
    trace = Trace("employees", req.mode, req.user)
    trace.step("Employee input", "info", f"{len(content)} characters" + (f" · card {req.card}" if req.card else ""))
    guard = Guard(trace, APP, req.mode == "protected", req.fault)
    try:
        sent = await guard.check("Policy preview (APP-ID employees)", text=content)
        trace.forwarded.append(sent)
        trace.act(f"SENT TO AI SERVICE: {sent}")
        trace.step("Sent to the AI service", "ok" if req.mode == "protected" else "info",
                   "content as the AI provider would receive it")
        return trace.result(guard.worst if req.mode == "protected" else ALLOW, "browser", sent)
    except Stop as s:
        trace.step("Stopped", s.decision, s.message)
        return trace.result(s.decision, "browser", s.message)


@app.post("/api/compare")
async def compare(req: RunRequest):
    return {"unprotected": await run(req.model_copy(update={"mode": "unprotected"})),
            "protected": await run(req.model_copy(update={"mode": "protected"}))}


# ------------------------------------------------------------------ catalog, documents, UI
@app.get("/api/catalog")
async def get_catalog():
    data = catalog()
    for c in data["cards"]:
        c["content"] = card_content(c) if c.get("action") != "visit" else ""
    data["documents"] = sorted(p.name for p in DOCS.iterdir() if p.is_file())
    return data


@app.get("/documents/{name}")
async def download(name: str):
    document_text(name)  # allowlist check
    return FileResponse(DOCS / name, filename=name)


@app.get("/health")
async def health():
    return {"status": "ok", "security_mode": ps.mode}


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {"simulated": ps.simulated})
