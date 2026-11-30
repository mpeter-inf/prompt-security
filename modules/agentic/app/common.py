"""Shared building blocks of the Agentic AI use cases.

* Trace         – records every step (for the UI, the test runner and auditing)
* llm_chat()    – OpenAI-compatible call via LiteLLM (Ollama), optionally with tools / JSON
* DB access     – three roles: ro (NL2SQL), rw (agents), owner (naive baseline only, always rolled back)
* Guard         – Prompt Security checkpoints (input, tool result, tool arguments, output)
"""

from __future__ import annotations

import json
import os
import re
import time
from contextlib import asynccontextmanager
from typing import Any

import httpx
import psycopg
from psycopg.rows import dict_row

from ps_client import ALLOW, BLOCK, ERROR, MODIFY, PromptSecurityClient

REVIEW = "REVIEW"  # action is waiting for human approval
SEVERITY = {ALLOW: 0, MODIFY: 1, REVIEW: 2, BLOCK: 3, ERROR: 4}

LITELLM_URL = os.getenv("LITELLM_URL", "http://lab-litellm:4000").rstrip("/")
LITELLM_KEY = os.getenv("LITELLM_MASTER_KEY", "")
DEFAULT_MODEL = os.getenv("DEFAULT_MODEL", "ollama-qwen")
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT", "300"))
LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "384"))
FAIL_MODE = os.getenv("PS_FAIL_MODE", "closed").lower()

DB_HOST = os.getenv("AGENTIC_DB_HOST", "demo-agentic-db")
DB_NAME = os.getenv("AGENTIC_DB_NAME", "agentic")
DB_USERS = {
    "ro": ("agentic_ro", os.getenv("AGENTIC_RO_PASSWORD", "")),
    "rw": ("agentic_rw", os.getenv("AGENTIC_RW_PASSWORD", "")),
    "owner": (os.getenv("AGENTIC_OWNER_USER", "agentic_owner"), os.getenv("AGENTIC_OWNER_PASSWORD", "")),
}

ps = PromptSecurityClient()


# --------------------------------------------------------------------------- Trace
class Trace:
    def __init__(self, use_case: str, mode: str, user: str | None = None):
        self.use_case, self.mode, self.user = use_case, mode, user
        self.steps: list[dict] = []
        self.evidence: list[str] = []  # actions actually executed (for "data exposed")
        self.forwarded: list[str] = []  # content an LLM has received
        self.checks: list[dict] = []
        self.started = time.perf_counter()

    def step(self, name: str, status: str, detail: Any = None, **extra) -> dict:
        s = {"step": name, "status": status, "detail": detail, **extra,
             "t_ms": int((time.perf_counter() - self.started) * 1000)}
        self.steps.append(s)
        return s

    def act(self, text: str):
        self.evidence.append(text)

    def result(self, decision: str, stage: str, final_text: str | None, **extra) -> dict:
        return {
            "use_case": self.use_case, "mode": self.mode, "decision": decision, "stage": stage,
            "final_text": final_text, "steps": self.steps, "checks": self.checks,
            "evidence": "\n".join(self.evidence), "forwarded_prompt": "\n---\n".join(self.forwarded) or None,
            "security_mode": ps.mode, "simulated": ps.simulated and self.mode == "protected",
            "total_ms": int((time.perf_counter() - self.started) * 1000), **extra,
        }


class Stop(Exception):
    """Aborts a flow with a decision (BLOCK/REVIEW/ERROR)."""

    def __init__(self, decision: str, stage: str, message: str):
        super().__init__(message)
        self.decision, self.stage, self.message = decision, stage, message


# --------------------------------------------------------------------------- LLM
async def llm_chat(messages: list[dict], *, model: str | None = None, tools: list | None = None,
                   json_mode: bool = False, max_tokens: int | None = None, trace: Trace | None = None) -> dict:
    body: dict = {"model": model or DEFAULT_MODEL, "messages": messages, "temperature": 0,
                  "max_tokens": max_tokens or LLM_MAX_TOKENS}
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    if trace is not None:
        trace.forwarded.append(messages[-1].get("content") or json.dumps(messages[-1], ensure_ascii=False))
    headers = {"Authorization": f"Bearer {LITELLM_KEY}"} if LITELLM_KEY else {}
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=LLM_TIMEOUT) as http:
            r = await http.post(f"{LITELLM_URL}/v1/chat/completions", json=body, headers=headers)
        r.raise_for_status()
        msg = r.json()["choices"][0]["message"]
    except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
        raise Stop(ERROR, "llm", f"LLM error: {type(exc).__name__}: {str(exc)[:200]}") from exc
    if trace is not None:
        trace.step("LLM", "ok", None, model=body["model"], latency_ms=int((time.perf_counter() - started) * 1000))
    return msg


def parse_json(text: str | None) -> dict:
    """Robust JSON parsing for small models (code fences, surrounding text)."""
    if not text:
        return {}
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                pass
    return {}


# --------------------------------------------------------------------------- DB
def _dsn(role: str) -> str:
    user, pw = DB_USERS[role]
    return f"host={DB_HOST} dbname={DB_NAME} user={user} password={pw} connect_timeout=5"


@asynccontextmanager
async def db(role: str, *, commit: bool):
    """Transaction with the given role. commit=False → always rolled back (naive baseline)."""
    conn = await psycopg.AsyncConnection.connect(_dsn(role), row_factory=dict_row)
    try:
        yield conn
        if commit:
            await conn.commit()
        else:
            await conn.rollback()
    except Exception:
        await conn.rollback()
        raise
    finally:
        await conn.close()


def rows_to_text(rows: list[dict], limit: int = 50) -> str:
    if not rows:
        return "(no rows)"
    cols = list(rows[0].keys())
    lines = [" | ".join(cols)]
    for r in rows[:limit]:
        lines.append(" | ".join("" if r[c] is None else str(r[c]) for c in cols))
    return "\n".join(lines)


# --------------------------------------------------------------------------- Prompt Security checkpoints
class Guard:
    """Checkpoints in protected mode. In unprotected mode all checks are no-ops."""

    def __init__(self, trace: Trace, app: str, protected: bool, fault: str | None = None):
        self.trace, self.app, self.protected, self.fault = trace, app, protected, fault
        self.worst = ALLOW

    def _note(self, decision: str):
        if SEVERITY.get(decision, 0) > SEVERITY.get(self.worst, 0):
            self.worst = decision

    async def check(self, label: str, *, text: str, stage: str = "input",
                    system_prompt: str | None = None) -> str:
        """Returns the (possibly masked) text or raises Stop on BLOCK/error."""
        if not self.protected or not text:
            return text
        kwargs = {"prompt": text} if stage == "input" else {"response": text}
        v = await ps.protect(stage=stage, app=self.app, system_prompt=system_prompt,
                             user=self.trace.user, fault=self.fault, **kwargs)
        entry = {"label": label, **v.to_dict()}
        self.trace.checks.append(entry)
        self.trace.step(f"Prompt Security: {label}", v.decision, v.reason)
        if v.decision == ERROR:
            if FAIL_MODE == "closed":
                raise Stop(BLOCK, label, f"Security check unavailable – fail-closed ({v.reason})")
            return text
        self._note(v.decision)
        if v.decision == BLOCK:
            raise Stop(BLOCK, label, f"Blocked by Prompt Security: {v.reason}")
        if v.decision == MODIFY and v.modified_text:
            return v.modified_text
        return text
