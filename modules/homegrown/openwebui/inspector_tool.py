"""
title: Prompt Security Inspector
author: AI Security Demo Lab
version: 0.1.0
description: Tool for any chat. Sends a text to Prompt Security through the lab portal and returns the decision, the reason and the raw protect request/response. Ask: "Check this text with Prompt Security: ..."
"""

import json
import re

import httpx
from pydantic import BaseModel, Field


class Tools:
    class Valves(BaseModel):
        PORTAL_URL: str = Field(default="http://lab-portal:8000", description="Internal URL of the lab portal")
        APP: str = Field(default="chat", description="App (APP-ID/policy) used for the check")
        TIMEOUT: int = Field(default=60)

    def __init__(self):
        self.valves = self.Valves()

    async def inspect_text(self, text: str, kind: str = "prompt") -> str:
        """
        Check a text with Prompt Security and show the decision (ALLOW, MODIFY, BLOCK), the reason and the raw
        request and response. Use it whenever the user asks to check or inspect a text.
        :param text: the exact text to check, unchanged
        :param kind: "prompt" for user input or "response" for a model answer
        """
        kind = "response" if kind == "response" else "prompt"
        try:
            async with httpx.AsyncClient(timeout=self.valves.TIMEOUT) as http:
                r = await http.post(self.valves.PORTAL_URL.rstrip("/") + "/api/inspector",
                                    json={"app": self.valves.APP, kind: text, "send": True})
        except httpx.HTTPError as exc:
            return f"Inspector unavailable ({type(exc).__name__}). Is the lab portal reachable?"
        if r.status_code != 200:
            return f"Inspector answered HTTP {r.status_code}."
        data = r.json()
        v = data.get("verdict") or {}
        reason = re.sub(r"\s+", " ", str(v.get("reason") or "-")).strip()
        return (f"Prompt Security decision: {v.get('decision')} ({kind}, app {self.valves.APP}"
                f"{', SIMULATED' if v.get('simulated') else ''}). Reason: {reason}.\n"
                f"Sanitized text: {v.get('modified_text') or '-'}\n"
                f"Request:\n{data.get('curl', '')}\nRaw response:\n{json.dumps(v.get('raw'), ensure_ascii=False)[:2000]}")
