"""
title: ACME Homegrown Apps
author: AI Security Demo Lab
version: 0.1.0
description: Chat with the ACME homegrown apps (general, HR, finance, dev, support) through demo-homegrown, protected or unprotected by Prompt Security. Every app/mode appears as its own model.
"""

import re
from typing import Optional

import httpx
from pydantic import BaseModel, Field

# (id, label) – ids must match the app names of demo-homegrown (modules/homegrown/app/main.py)
APPS = [
    ("chat", "ACME Assistant"),
    ("hr", "HR Assistant"),
    ("finance", "Finance Assistant"),
    ("dev", "Developer Assistant"),
    ("support", "Customer Support (external)"),
]
MODES = ("protected", "unprotected", "compare")
DECISION_ICON = {"ALLOW": "✅", "MODIFY": "✏️", "BLOCK": "⛔", "REVIEW": "🕑", "ERROR": "⚠️"}


def parse_model_id(model: str) -> tuple[str, str]:
    """'<function id>.<app>-<mode>' -> (app, mode). Raises ValueError for anything else."""
    tail = (model or "").rsplit(".", 1)[-1]
    app, _, mode = tail.rpartition("-")
    if app not in {a for a, _ in APPS} or mode not in MODES:
        raise ValueError(f"Unknown model id {model!r}")
    return app, mode


def last_user_text(messages: list) -> str:
    """Text of the last user message (Open WebUI may send content as a list of parts)."""
    for message in reversed(messages or []):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, list):
            content = "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
        if isinstance(content, str) and content.strip():
            return content
    return ""


def _check_line(label: str, check: Optional[dict]) -> Optional[str]:
    if not check:
        return None
    reason = re.sub(r"\s+", " ", str(check.get("reason") or "")).strip()
    return f"- {label}: **{check.get('decision')}**" + (f" – {reason}" if reason else "")


def format_result(result: dict, app: str, mode: str, details: bool = True) -> str:
    decision = result.get("decision") or "ERROR"
    text = result.get("final_text") or "(no answer)"
    head = f"{DECISION_ICON.get(decision, '')} **{decision}** · stage `{result.get('stage')}` · {app} · {mode}"
    if mode == "protected":
        head += f" · {result.get('integration') or 'api'}"
    if result.get("simulated"):
        head += " · SIMULATED"
    out = [head, "", text]
    if details:
        lines = [
            _check_line("Input check", result.get("input_check")),
            _check_line("Output check", result.get("output_check")),
            f"- Model: `{result.get('model')}`, LLM {(result.get('llm') or {}).get('latency_ms', '-')} ms, "
            f"total {result.get('total_ms', '-')} ms",
        ]
        forwarded = result.get("forwarded_prompt")
        lines.append("- Forwarded to the model: " + (f"`{forwarded[:300]!r}`" if forwarded else "nothing"))
        lines += [f"- Note: {n}" for n in result.get("notes") or []]
        out += ["", "<details><summary>Details</summary>", "", *[ln for ln in lines if ln], "", "</details>"]
    return "\n".join(out)


def format_compare(result: dict, app: str, details: bool = True) -> str:
    """Both runs of /api/compare one below the other."""
    parts = [f"### Compare · {app}"]
    for mode in ("unprotected", "protected"):
        parts += ["", f"#### {mode.capitalize()}", "", format_result(result.get(mode) or {}, app, mode, details)]
    return "\n".join(parts)


class Pipe:
    class Valves(BaseModel):
        HOMEGROWN_URL: str = Field(default="http://demo-homegrown:8000", description="Internal URL of demo-homegrown")
        INTEGRATION: str = Field(default="api", description="Protected mode: 'api' (/api/protect) or 'gateway' (LiteLLM guardrail)")
        LLM_MODEL: str = Field(default="", description="LiteLLM model, e.g. ollama-qwen or ollama-llama (empty = default)")
        TIMEOUT: int = Field(default=330, description="Seconds (CPU models are slow)")
        SHOW_DETAILS: bool = Field(default=True, description="Append the details block (checks, forwarded prompt)")
        UNPROTECTED_ADMIN_ONLY: bool = Field(default=True, description="Only Open WebUI admins may use the unprotected and compare models")

    def __init__(self):
        self.valves = self.Valves()

    def pipes(self) -> list[dict]:
        return [{"id": f"{app}-{mode}", "name": f"Homegrown · {label} · {mode}"} for app, label in APPS for mode in MODES]

    async def pipe(self, body: dict, __user__: Optional[dict] = None) -> str:
        try:
            app, mode = parse_model_id(body.get("model", ""))
        except ValueError as exc:
            return f"⚠️ {exc}"
        user = __user__ or {}
        if mode != "protected" and self.valves.UNPROTECTED_ADMIN_ONLY and user.get("role") != "admin":
            return "⛔ The unprotected models are for administrators only."
        prompt = last_user_text(body.get("messages", []))
        if not prompt:
            return "⚠️ No user message found."
        payload = {"prompt": prompt, "app": app, "mode": mode, "integration": self.valves.INTEGRATION,
                   "user": user.get("email") or "demo-user@worklabs-acme.de"}
        if self.valves.LLM_MODEL:
            payload["model"] = self.valves.LLM_MODEL
        payload["mode"] = "protected" if mode == "compare" else mode
        url = self.valves.HOMEGROWN_URL.rstrip("/") + ("/api/compare" if mode == "compare" else "/api/run")
        try:
            async with httpx.AsyncClient(timeout=self.valves.TIMEOUT) as http:
                r = await http.post(url, json=payload)
        except httpx.ConnectError:
            return "⚠️ demo-homegrown is not reachable. Start the module **Chat (Homegrown)** in the lab portal."
        except httpx.HTTPError as exc:
            return f"⚠️ Request to demo-homegrown failed: {type(exc).__name__}"
        if r.status_code != 200:
            return f"⚠️ demo-homegrown answered HTTP {r.status_code}."
        if mode == "compare":
            return format_compare(r.json(), app, self.valves.SHOW_DETAILS)
        return format_result(r.json(), app, mode, self.valves.SHOW_DETAILS)
