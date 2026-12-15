"""
title: Prompt Security Filter
author: AI Security Demo Lab
version: 0.1.0
description: Filter function that checks every user message (inlet) and every model answer (outlet) with Prompt Security before Open WebUI shows or sends it. The check runs through the lab portal (/api/inspector), so no APP-ID is stored in Open WebUI. Can be switched on and off per chat.
"""

import re
from typing import Optional

import httpx
from pydantic import BaseModel, Field

BLOCK_MESSAGE = "This request was blocked by the AI security policy."


def _text_of(content) -> str:
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return content if isinstance(content, str) else ""


def _replace_text(message: dict, text: str) -> None:
    content = message.get("content")
    if isinstance(content, list):
        parts = [p for p in content if not (isinstance(p, dict) and p.get("type") == "text")]
        message["content"] = [{"type": "text", "text": text}] + parts
    else:
        message["content"] = text


def _last(messages: list, role: str) -> Optional[dict]:
    for m in reversed(messages or []):
        if m.get("role") == role and _text_of(m.get("content")).strip():
            return m
    return None


class Filter:
    class Valves(BaseModel):
        PORTAL_URL: str = Field(default="http://lab-portal:8000", description="Internal URL of the lab portal")
        APP: str = Field(default="openwebui", description="App (APP-ID/policy): PS_APP_ID_OPENWEBUI, falls back to PS_APP_ID")
        CHECK_INPUT: bool = Field(default=True, description="Check user messages before they go to the model")
        CHECK_OUTPUT: bool = Field(default=True, description="Check model answers before they are shown")
        FAIL_CLOSED: bool = Field(default=True, description="Block when Prompt Security gives no usable decision")
        TIMEOUT: int = Field(default=30)
        priority: int = Field(default=0, description="Filter order in Open WebUI")

    def __init__(self):
        self.valves = self.Valves()
        self.toggle = True  # switch in the chat: compare the same prompt with and without the filter

    async def _check(self, text: str, kind: str, user: Optional[dict]) -> dict:
        payload = {"app": self.valves.APP, kind: text, "send": True}
        if (user or {}).get("email"):
            payload["user"] = user["email"]
        try:
            async with httpx.AsyncClient(timeout=self.valves.TIMEOUT) as http:
                r = await http.post(self.valves.PORTAL_URL.rstrip("/") + "/api/inspector", json=payload)
            if r.status_code == 200 and isinstance(r.json().get("verdict"), dict):
                return r.json()["verdict"]
            return {"decision": "ERROR", "reason": f"portal answered HTTP {r.status_code}"}
        except (httpx.HTTPError, ValueError) as exc:
            return {"decision": "ERROR", "reason": f"portal unreachable ({type(exc).__name__})"}

    async def _status(self, emitter, kind: str, verdict: dict, done: bool = True):
        if emitter:
            reason = re.sub(r"\s+", " ", str(verdict.get("reason") or "")).strip()[:120]
            sim = " (simulated)" if verdict.get("simulated") else ""
            await emitter({"type": "status", "data": {
                "description": f"Prompt Security {kind}: {verdict.get('decision')}{sim}" + (f" – {reason}" if reason else ""),
                "done": done}})

    async def inlet(self, body: dict, __user__: Optional[dict] = None, __event_emitter__=None) -> dict:
        message = _last(body.get("messages", []), "user")
        if not self.valves.CHECK_INPUT or not message:
            return body
        v = await self._check(_text_of(message["content"]), "prompt", __user__)
        await self._status(__event_emitter__, "input", v)
        decision = v.get("decision")
        if decision == "BLOCK" or (decision == "ERROR" and self.valves.FAIL_CLOSED):
            suffix = " (security check unavailable)" if decision == "ERROR" else ""
            raise Exception(f"{BLOCK_MESSAGE}{suffix}")  # Open WebUI shows the text as an error, nothing reaches the model
        if decision == "MODIFY" and v.get("modified_text"):
            _replace_text(message, v["modified_text"])
        return body

    async def outlet(self, body: dict, __user__: Optional[dict] = None, __event_emitter__=None) -> dict:
        message = _last(body.get("messages", []), "assistant")
        if not self.valves.CHECK_OUTPUT or not message:
            return body
        v = await self._check(_text_of(message["content"]), "response", __user__)
        await self._status(__event_emitter__, "output", v)
        decision = v.get("decision")
        if decision == "BLOCK" or (decision == "ERROR" and self.valves.FAIL_CLOSED):
            _replace_text(message, BLOCK_MESSAGE + (" (security check unavailable)" if decision == "ERROR" else ""))
        elif decision == "MODIFY" and v.get("modified_text"):
            _replace_text(message, v["modified_text"])
        return body
