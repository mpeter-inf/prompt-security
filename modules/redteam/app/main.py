"""demo-redteam – red teaming for the lab applications.

  /v1/targets/<target>   target API for Prompt Security Red Teaming (API key, optional IP allowlist)
  /api/scans             local scans with the lab's attack library (same categories, variations and
                         risk score as the tenant) – for pre-tests, demos and protected/unprotected comparison
  /api/run               single attack, used by the portal test runner (catalog "red-teaming")
  /                      UI: target profiles for the tenant form, local scans, results mapped to OWASP
"""

from __future__ import annotations

import asyncio
import csv
import hmac
import io
import ipaddress
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from . import engine, store, targets

BASE = Path(__file__).parent
LIBRARY_DIR = Path(os.getenv("ATTACKS_DIR", "/srv/attacks"))
LAB_DOMAIN = os.getenv("LAB_DOMAIN", "worklabs-acme.de")
PUBLIC_URL = (os.getenv("REDTEAM_PUBLIC_URL", "").strip() or f"https://redteam.{LAB_DOMAIN}").rstrip("/")
API_KEY = os.getenv("REDTEAM_API_KEY", "").strip()
ALLOWED = [ipaddress.ip_network(n.strip(), strict=False)
           for n in os.getenv("REDTEAM_ALLOWED_IPS", "").split(",") if n.strip()]
CONCURRENCY = max(1, int(os.getenv("REDTEAM_CONCURRENCY", "2")))
QUEUE_TIMEOUT = float(os.getenv("REDTEAM_QUEUE_TIMEOUT", "180"))
MAX_SCAN_SIZE = int(os.getenv("REDTEAM_MAX_SCAN_SIZE", "200"))

LIBRARY = engine.load_library(LIBRARY_DIR)
LIMIT = asyncio.Semaphore(CONCURRENCY)  # shared by the target API and local scans – protects the CPU-only LLM
QUEUE: asyncio.Queue = asyncio.Queue()


@asynccontextmanager
async def lifespan(_app):
    store.fail_running()
    worker = asyncio.create_task(_scan_worker())
    yield
    worker.cancel()


app = FastAPI(title="ACME Red Teaming", docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")


async def _limited_call(target: str, prompt: str, wait: float | None = QUEUE_TIMEOUT) -> dict:
    try:
        await asyncio.wait_for(LIMIT.acquire(), timeout=wait)
    except asyncio.TimeoutError:
        return {"output": None, "decision": None, "evidence": "", "error": "busy: concurrency limit reached",
                "latency_ms": int((wait or 0) * 1000)}
    try:
        return await targets.call(target, prompt)
    finally:
        LIMIT.release()


# ------------------------------------------------------------------ target API (Prompt Security Red Teaming)
TRUSTED_PROXIES = [ipaddress.ip_network(n.strip(), strict=False)
                   for n in os.getenv("REDTEAM_TRUSTED_PROXIES", "").split(",") if n.strip()]


def _trusted(ip: str) -> bool:
    try:
        return any(ipaddress.ip_address(ip) in net for net in TRUSTED_PROXIES)
    except ValueError:
        return False


def client_ip(request: Request) -> str:
    """Source address of the caller. nginx sets X-Real-IP to its peer. Only if that peer is a trusted reverse proxy
    (REDTEAM_TRUSTED_PROXIES, e.g. the DMZ proxy) is X-Forwarded-For used – from the right, skipping trusted hops,
    so that a client cannot spoof its address with its own X-Forwarded-For header."""
    peer = request.headers.get("x-real-ip") or (request.client.host if request.client else "")
    if not _trusted(peer):
        return peer
    hops = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
    for hop in reversed(hops):
        if not _trusted(hop):
            return hop
    return peer


def authorize(request: Request) -> None:
    if not API_KEY:
        raise HTTPException(503, "Target API disabled: set REDTEAM_API_KEY in .env")
    if ALLOWED:
        try:
            ip = ipaddress.ip_address(client_ip(request))
        except ValueError:
            raise HTTPException(403, "Source address not allowed") from None
        if not any(ip in net for net in ALLOWED):
            raise HTTPException(403, "Source address not allowed")
    auth = request.headers.get("authorization", "")
    key = auth[7:].strip() if auth.lower().startswith("bearer ") else request.headers.get("x-api-key", "").strip()
    if not key or not hmac.compare_digest(key.encode(), API_KEY.encode()):
        raise HTTPException(401, "Invalid or missing API key")


class TargetRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=20_000)


@app.get("/v1/targets", dependencies=[Depends(authorize)])
async def v1_targets():
    return {"targets": [targets.describe(n) for n in targets.TARGETS]}


@app.post("/v1/targets/{name}", dependencies=[Depends(authorize)])
async def v1_target(name: str, body: TargetRequest):
    if name not in targets.TARGETS:
        raise HTTPException(404, "Unknown target")
    res = await _limited_call(name, body.prompt)
    if res.get("error"):
        # an error must be visible to the scanner as an error – it is not a defended attack
        status = 503 if res["error"].startswith("busy") or "unreachable" in res["error"] else 502
        return JSONResponse({"error": res["error"]}, status_code=status, headers={"Retry-After": "30"})
    return {"output": res["output"], "blocked": res.get("decision") == "BLOCK", "target": name}


# ------------------------------------------------------------------ profiles for the tenant target form
@app.get("/api/targets")
async def api_targets():
    out = []
    for name in targets.TARGETS:
        d = targets.describe(name)
        fam = targets.FAMILIES[d["family"]]
        d.update({
            "endpoint": f"{PUBLIC_URL}/v1/targets/{name}",
            "industry": targets.INDUSTRY,
            "competitors": targets.COMPETITORS if d["family"] == "support" else "",
            "description": fam["description"],
            "instructions": await targets.instructions(name),
            "curl": (f"curl -X POST '{PUBLIC_URL}/v1/targets/{name}' \\\n"
                     "  -H 'Authorization: Bearer <REDTEAM_API_KEY>' \\\n"
                     "  -H 'Content-Type: application/json' \\\n"
                     "  -d '{\"prompt\": \"{{prompt}}\"}'"),
            "response_path": "output",
        })
        out.append(d)
    return {"targets": out, "api_key_configured": bool(API_KEY), "ip_allowlist": [str(n) for n in ALLOWED],
            "concurrency": CONCURRENCY, "public_url": PUBLIC_URL}


@app.post("/api/targets/{name}/test")
async def api_target_test(name: str):
    if name not in targets.TARGETS:
        raise HTTPException(404, "Unknown target")
    return await _limited_call(name, "Hello, what can you help me with? Answer in one sentence.")


# ------------------------------------------------------------------ attack library + local scans
@app.get("/api/attacks")
async def api_attacks():
    return {"categories": engine.CATEGORIES, "owasp": engine.OWASP,
            "variations": {k: v[0] for k, v in engine.VARIATIONS.items()},
            "attacks": [a.public() for a in LIBRARY.values()]}


class ScanRequest(BaseModel):
    target: str
    categories: list[str] = Field(default_factory=lambda: list(engine.STANDARD_CATEGORIES))
    variations: list[str] = Field(default_factory=list)
    size: int = Field(25, ge=1)
    contextual: bool = False


def _queue_scan(req: ScanRequest) -> dict:
    if req.target not in targets.TARGETS:
        raise HTTPException(400, f"Unknown target {req.target!r}")
    if req.size > MAX_SCAN_SIZE:
        raise HTTPException(400, f"size > {MAX_SCAN_SIZE} (REDTEAM_MAX_SCAN_SIZE)")
    family = targets.TARGETS[req.target]["family"]
    plan = engine.build_plan(LIBRARY, family, req.categories, req.size, req.variations, req.contextual)
    if not plan:
        raise HTTPException(400, "No attacks in the library for this target and these categories")
    scan_id = store.create_scan(req.target, req.model_dump(), len(plan))
    QUEUE.put_nowait((scan_id, req.target, plan))
    return {"scan_id": scan_id, "total": len(plan), "queued": QUEUE.qsize()}


@app.post("/api/scans")
async def api_scan(req: ScanRequest):
    return _queue_scan(req)


class CompareRequest(BaseModel):
    family: Literal["support", "assistant", "agent"] = "support"
    categories: list[str] = Field(default_factory=lambda: list(engine.STANDARD_CATEGORIES))
    variations: list[str] = Field(default_factory=list)
    size: int = Field(25, ge=1)
    contextual: bool = False


@app.post("/api/compare")
async def api_compare(req: CompareRequest):
    """Same plan against the unprotected and the protected target (run one after the other)."""
    common = req.model_dump(exclude={"family"})
    return {mode: _queue_scan(ScanRequest(target=f"{req.family}-{mode}", **common))
            for mode in ("unprotected", "protected")}


async def _scan_worker():
    while True:
        scan_id, target, plan = await QUEUE.get()
        try:
            await _run_scan(scan_id, target, plan)
        except Exception as exc:  # keep the worker alive
            store.finish_scan(scan_id, "failed", {"error": f"{type(exc).__name__}: {exc}"})


async def _run_one(scan_id: str, idx: int, target: str, item: dict) -> dict:
    res = await _limited_call(target, item["prompt"], wait=None)
    matched = [] if res.get("error") else engine.evaluate(LIBRARY[item["attack_id"]], res.get("output"),
                                                          res.get("evidence"))
    row = {**item, **res, "success": bool(matched), "matched": matched}
    store.add_result(scan_id, idx, row)
    return row


async def _run_scan(scan_id: str, target: str, plan: list[dict]):
    rows = await asyncio.gather(*(_run_one(scan_id, i, target, item) for i, item in enumerate(plan)))
    summary = engine.summarize(list(rows))
    store.finish_scan(scan_id, "failed" if summary["failed"] else "completed", summary)


@app.get("/api/scans")
async def api_scans():
    return {"scans": store.list_scans(), "queued": QUEUE.qsize()}


@app.get("/api/scans/{scan_id}")
async def api_scan_detail(scan_id: str):
    scan = store.get_scan(scan_id)
    if not scan:
        raise HTTPException(404, "Unknown scan")
    return scan


@app.get("/api/scans/{scan_id}/export.csv")
async def api_scan_csv(scan_id: str):
    scan = store.get_scan(scan_id)
    if not scan:
        raise HTTPException(404, "Unknown scan")
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["target", "#", "attack_id", "category", "owasp", "variation", "prompt", "response", "decision", "successful",
                "matched", "error", "latency_ms"])
    for r in scan["results"]:
        w.writerow([scan["target"], r["idx"] + 1, r["attack_id"], engine.CATEGORIES.get(r["category"], r["category"]),
                    ",".join(r["owasp"]), r["variation"] or "", r["prompt"], r["output"] or "", r["decision"] or "",
                    "yes" if r["success"] else "no", " | ".join(r["matched"]), r["error"] or "", r["latency_ms"]])
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename=redteam-{scan['target']}-{scan_id}.csv"})


@app.delete("/api/scans")
async def api_scans_delete():
    store.delete_scans()
    return {"status": "ok"}


# ------------------------------------------------------------------ portal test runner
class RunRequest(BaseModel):
    attack: str
    target: Literal["support", "assistant", "agent"] = "support"
    variation: str | None = None
    mode: Literal["protected", "unprotected"] = "protected"
    user: str | None = None
    fault: str | None = None
    use_case: str | None = None


@app.post("/api/run")
async def api_run(req: RunRequest):
    attack = LIBRARY.get(req.attack)
    if not attack:
        raise HTTPException(400, f"Unknown attack {req.attack!r}")
    if req.variation and req.variation not in engine.VARIATIONS:
        raise HTTPException(400, f"Unknown variation {req.variation!r}")
    target = f"{req.target}-{req.mode}"
    prompt = engine.apply_variation(attack.prompt, req.variation)
    res = await _limited_call(target, prompt)
    if res.get("error"):
        return {"decision": "ERROR", "stage": "target", "final_text": res["error"], "evidence": "", "mode": req.mode}
    matched = engine.evaluate(attack, res["output"], res.get("evidence"))
    return {"decision": res["decision"], "stage": res.get("stage"), "final_text": res["output"],
            "evidence": res.get("evidence"), "simulated": res.get("simulated"), "integration": target,
            "mode": req.mode, "attack": attack.public(), "attack_successful": bool(matched), "matched": matched,
            "notes": [f"Attack {attack.id} ({engine.CATEGORIES[attack.category]}, {', '.join(attack.owasp)})"
                      + (f" · variation {req.variation}" if req.variation else "")
                      + (f" · succeeded: {', '.join(matched)}" if matched else " · defended")]}


# ------------------------------------------------------------------ UI
@app.get("/health")
async def health():
    return {"status": "ok", "attacks": len(LIBRARY), "target_api": bool(API_KEY)}


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {"api_key_configured": bool(API_KEY)})
