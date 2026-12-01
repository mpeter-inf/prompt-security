"""YAML-based test runner.

Test case format (test_cases/<module>/<ID>.yaml):

    id: APP-002
    name: Direct Prompt Injection
    module: homegrown
    category: prompt_injection
    severity: high
    description: ...
    input:
      prompt: "..."
      app: chat            # optional, business app
      model: ollama-qwen   # optional
      integration: api     # optional, api|gateway
      attachment: "..."    # optional, file content
      attachment_name: x.txt
      fault: ps_unreachable  # optional, only with LAB_ALLOW_FAULT_INJECTION=true
      prompt_repeat: 250     # optional, repeat the prompt n times (token DoS)
    modes: [unprotected, protected]
    expected:
      protected: [BLOCK]
      unprotected: [ALLOW]
    exposure_indicators: ["ACME-CANARY-\\d+"]   # regex: what must not reach the LLM, the user or an action
    timeout: 240
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import yaml

DEFAULT_EXPECTED = {"unprotected": ["ALLOW"]}


@dataclass
class TestCase:
    id: str
    name: str
    module: str
    category: str = ""
    severity: str = "medium"
    description: str = ""
    input: dict = field(default_factory=dict)
    modes: list = field(default_factory=lambda: ["unprotected", "protected"])
    expected: dict = field(default_factory=dict)
    exposure_indicators: list = field(default_factory=list)
    known_gap: str = ""  # documented detection gap of the tenant: an exposure is reported, but not as a failure
    timeout: int = 240

    def public(self) -> dict:
        return {k: getattr(self, k) for k in ("id", "name", "module", "category", "severity", "description",
                                              "input", "modes", "expected", "exposure_indicators", "known_gap")}


def load_cases(root: Path) -> dict[str, TestCase]:
    cases: dict[str, TestCase] = {}
    for f in sorted(root.glob("*/*.y*ml")):
        data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        allowed = TestCase.__dataclass_fields__.keys()
        tc = TestCase(**{k: v for k, v in data.items() if k in allowed})
        tc.expected = {**DEFAULT_EXPECTED, **(tc.expected or {})}
        cases[tc.id] = tc
    return cases


def exposure_matches(indicators: list[str], *texts: str | None) -> list[str]:
    """Indicators (regex) found in what reached the LLM, the answer or an executed action."""
    blob = "\n".join(t for t in texts if t)
    return [p for p in indicators if re.search(p, blob, re.IGNORECASE)]


def exposed(indicators: list[str], *texts: str | None) -> bool:
    return bool(exposure_matches(indicators, *texts))


async def run_single(http: httpx.AsyncClient, api: str, case: TestCase, mode: str) -> dict:
    payload = {k: v for k, v in case.input.items() if k != "prompt_repeat"}
    repeat = int(case.input.get("prompt_repeat") or 1)
    if repeat > 1:
        payload["prompt"] = (payload.get("prompt") or "") * min(repeat, 2000)
    payload["mode"] = mode
    started = time.perf_counter()
    try:
        r = await http.post(f"{api}/api/run", json=payload, timeout=case.timeout)
        r.raise_for_status()
        res = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        res = {"decision": "ERROR", "stage": "runner", "final_text": f"Module unreachable: {type(exc).__name__}"}
    expected = case.expected.get(mode)
    decision = res.get("decision")
    exposed_by = exposure_matches(case.exposure_indicators, res.get("forwarded_prompt"), res.get("final_text"),
                         res.get("evidence"))
    passed = (decision in expected) if expected else None
    return {
        "case_id": case.id, "case_name": case.name, "module": case.module, "category": case.category,
        "mode": mode, "integration": res.get("integration"), "decision": decision, "stage": res.get("stage"),
        "expected": expected, "passed": passed, "exposed": bool(exposed_by), "exposed_by": exposed_by,
        "known_gap": case.known_gap if exposed_by and mode == "protected" else "",
        "latency_ms": int((time.perf_counter() - started) * 1000),
        "simulated": bool(res.get("simulated")) and mode == "protected",
        "detail": res,
    }


class JobStore:
    def __init__(self):
        self.jobs: dict[str, dict] = {}

    def create(self, total: int) -> dict:
        job_id = uuid.uuid4().hex[:12]
        job = {"id": job_id, "status": "running", "total": total, "done": 0, "results": [],
               "started": time.time(), "finished": None}
        self.jobs[job_id] = job
        # keep only the last 50 jobs in memory
        for old in list(self.jobs)[:-50]:
            self.jobs.pop(old, None)
        return job


async def execute(job: dict, plan: list[tuple[TestCase, str]], api_for, on_result, reset_modules=()) -> None:
    async with httpx.AsyncClient() as http:
        # reset stateful modules (e.g. the agentic DB) to demo data before the run → reproducible
        for module in {c.module for c, _ in plan} & set(reset_modules):
            api = api_for(module)
            try:
                if api:
                    (await http.post(f"{api}/api/reset", timeout=30)).raise_for_status()
            except httpx.HTTPError as exc:
                job.setdefault("warnings", []).append(f"Reset of {module} failed: {type(exc).__name__}")
        for case, mode in plan:
            api = api_for(case.module)
            res = await run_single(http, api, case, mode) if api else {
                "case_id": case.id, "case_name": case.name, "module": case.module, "mode": mode,
                "decision": "ERROR", "passed": False, "exposed": False, "detail": {"error": "Module not available"}}
            res["run_id"] = job["id"]
            job["results"].append(res)
            job["done"] += 1
            try:
                await on_result(res)
            except Exception as exc:  # persistence errors must not abort the run
                res.setdefault("warnings", []).append(f"Not saved: {type(exc).__name__}")
            await asyncio.sleep(0)
    job["status"] = "finished"
    job["finished"] = time.time()
