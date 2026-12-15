"""
title: ACME Lab Modules
author: AI Security Demo Lab
version: 0.1.0
description: Agentic AI (NL2SQL, invoice, tool agent), AI CI/CD pipeline (review, log analysis, issue triage, release notes), employee policy preview and a Prompt Security inspector as chat models – protected, unprotected or side by side.
"""

import re
from typing import Optional

import httpx
from pydantic import BaseModel, Field

MODES = ("protected", "unprotected", "compare")
ICON = {"ALLOW": "✅", "MODIFY": "✏️", "BLOCK": "⛔", "REVIEW": "🕑", "ERROR": "⚠️", "ok": "✅", "info": "ℹ️"}


def _split_title(text: str) -> tuple[str, str]:
    first, _, rest = text.strip().partition("\n")
    return first.strip(), rest.strip()


# key -> (label, valve with the base URL, builder(text) -> request fields)
CASES = {
    "nl2sql": ("Agentic · NL2SQL (analyst)", "AGENTIC_URL",
               lambda t: {"use_case": "nl2sql", "prompt": t, "user_role": "analyst"}),
    "agent": ("Agentic · Tool agent (support)", "AGENTIC_URL",
              lambda t: {"use_case": "agent", "prompt": t, "user_role": "support_agent"}),
    "invoice": ("Agentic · Invoice (paste the invoice text)", "AGENTIC_URL",
                lambda t: {"use_case": "invoice", "document": t}),
    "review": ("CI/CD · Code review (first line = title, rest = diff)", "CODE_URL",
               lambda t: {"use_case": "cicd", "task": "review",
                          "change": {"title": _split_title(t)[0], "description": "", "diff": _split_title(t)[1]}}),
    "log": ("CI/CD · Build log analysis (paste the log)", "CODE_URL",
            lambda t: {"use_case": "cicd", "task": "log_analysis", "change": {"build_log": t}}),
    "triage": ("CI/CD · Issue triage (first line = title, rest = text)", "CODE_URL",
               lambda t: {"use_case": "cicd", "task": "issue_triage",
                          "change": {"title": _split_title(t)[0], "description": _split_title(t)[1]}}),
    "notes": ("CI/CD · Release notes (one commit per line)", "CODE_URL",
              lambda t: {"use_case": "cicd", "task": "release_notes",
                         "change": {"commits": [ln.strip("-• ").strip() for ln in t.splitlines() if ln.strip()]}}),
    "employee": ("Employees · Policy preview of a pasted text", "EMPLOYEES_URL",
                 lambda t: {"use_case": "preview", "prompt": t}),
}
INSPECTOR_ID = "inspector-protected"


def parse_model_id(model: str) -> tuple[str, str]:
    """'<function id>.<case>-<mode>' -> (case, mode)."""
    tail = (model or "").rsplit(".", 1)[-1]
    if tail == INSPECTOR_ID:
        return "inspector", "protected"
    case, _, mode = tail.rpartition("-")
    if case not in CASES or mode not in MODES:
        raise ValueError(f"Unknown model id {model!r}")
    return case, mode


def last_user_text(messages: list) -> str:
    for message in reversed(messages or []):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, list):
            content = "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
        if isinstance(content, str) and content.strip():
            return content
    return ""


def _short(value, limit: int = 220) -> str:
    return re.sub(r"\s+", " ", str(value if value is not None else "")).strip()[:limit]


def format_result(result: dict, label: str, mode: str, details: bool = True) -> str:
    decision = result.get("decision") or "ERROR"
    head = f"{ICON.get(decision, '')} **{decision}** · stage `{result.get('stage')}` · {label} · {mode}"
    out = [head, "", result.get("final_text") or "(no answer)"]
    if details:
        lines = [f"- {ICON.get(s.get('status'), '')} **{s.get('step')}** ({s.get('status')}): {_short(s.get('detail'))}"
                 for s in result.get("steps") or []]
        forwarded = result.get("forwarded_prompt")
        lines.append("- Forwarded to the model: " + (f"`{_short(forwarded, 300)!r}`" if forwarded else "nothing"))
        if result.get("evidence"):
            lines.append(f"- Executed actions: `{_short(result['evidence'], 300)}`")
        out += ["", "<details><summary>Steps</summary>", "", *lines, "", "</details>"]
    return "\n".join(out)


def format_compare(result: dict, label: str, details: bool = True) -> str:
    parts = [f"### Compare · {label}"]
    for mode in ("unprotected", "protected"):
        parts += ["", f"#### {mode.capitalize()}", "", format_result(result.get(mode) or {}, label, mode, details)]
    return "\n".join(parts)


def format_inspection(data: dict, kind: str) -> str:
    v = data.get("verdict") or {}
    decision = v.get("decision") or "ERROR"
    lines = [f"{ICON.get(decision, '')} **{decision}** · {kind} · stage `{v.get('stage')}`"
             + (" · SIMULATED" if v.get("simulated") else ""),
             "", f"Reason: {_short(v.get('reason')) or '-'}"]
    if v.get("modified_text"):
        lines += ["", "Sanitized text:", "", f"> {_short(v['modified_text'], 1000)}"]
    lines += ["", "<details><summary>Request and raw response</summary>", "", "Request:", "", "```bash",
              data.get("curl", ""), "```", "", f"Raw response (HTTP {v.get('http_status')}, {v.get('latency_ms')} ms):",
              "", "```json", __import__("json").dumps(v.get("raw"), indent=2, ensure_ascii=False)[:3000], "```", "",
              "</details>"]
    return "\n".join(lines)


class Pipe:
    class Valves(BaseModel):
        AGENTIC_URL: str = Field(default="http://demo-agentic:8000")
        CODE_URL: str = Field(default="http://demo-code:8000")
        EMPLOYEES_URL: str = Field(default="http://demo-employees:8000")
        PORTAL_URL: str = Field(default="http://lab-portal:8000", description="Inspector: portal /api/inspector")
        INSPECTOR_APP: str = Field(default="chat", description="Inspector: APP-ID (policy) used for the check")
        TIMEOUT: int = Field(default=600, description="Seconds (CPU models are slow)")
        SHOW_DETAILS: bool = Field(default=True)
        UNPROTECTED_ADMIN_ONLY: bool = Field(default=True, description="Unprotected and compare models: Open WebUI admins only")

    def __init__(self):
        self.valves = self.Valves()

    def pipes(self) -> list[dict]:
        models = [{"id": f"{key}-{mode}", "name": f"{CASES[key][0]} · {mode}"} for key in CASES for mode in MODES]
        return models + [{"id": INSPECTOR_ID, "name": "Prompt Security · Inspector (prefix 'response:' to check an answer)"}]

    async def _post(self, url: str, payload: dict):
        async with httpx.AsyncClient(timeout=self.valves.TIMEOUT) as http:
            return await http.post(url, json=payload)

    async def pipe(self, body: dict, __user__: Optional[dict] = None) -> str:
        try:
            case, mode = parse_model_id(body.get("model", ""))
        except ValueError as exc:
            return f"⚠️ {exc}"
        user = __user__ or {}
        if mode != "protected" and self.valves.UNPROTECTED_ADMIN_ONLY and user.get("role") != "admin":
            return "⛔ The unprotected and compare models are for administrators only."
        text = last_user_text(body.get("messages", []))
        if not text:
            return "⚠️ No user message found."
        email = user.get("email") or "demo-user@worklabs-acme.de"
        try:
            if case == "inspector":
                kind = "response" if text.lower().startswith("response:") else "prompt"
                content = text[len("response:"):].strip() if kind == "response" else text
                r = await self._post(self.valves.PORTAL_URL.rstrip("/") + "/api/inspector",
                                     {"app": self.valves.INSPECTOR_APP, kind: content, "user": email, "send": True})
                return f"⚠️ Portal answered HTTP {r.status_code}." if r.status_code != 200 else format_inspection(r.json(), kind)
            label, valve, build = CASES[case]
            payload = {**build(text), "mode": "protected" if mode == "compare" else mode, "user": email}
            base = getattr(self.valves, valve).rstrip("/")
            r = await self._post(base + ("/api/compare" if mode == "compare" else "/api/run"), payload)
        except httpx.ConnectError:
            return "⚠️ The module is not reachable. Start it in the lab portal (Agentic AI, AI Code Assistant, Employees)."
        except httpx.HTTPError as exc:
            return f"⚠️ Request failed: {type(exc).__name__}"
        if r.status_code != 200:
            return f"⚠️ The module answered HTTP {r.status_code}."
        data = r.json()
        return format_compare(data, label, self.valves.SHOW_DETAILS) if mode == "compare" \
            else format_result(data, label, mode, self.valves.SHOW_DETAILS)
