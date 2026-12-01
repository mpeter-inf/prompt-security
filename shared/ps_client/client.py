"""Client for the Prompt Security Protect API.

    POST https://eunorth.prompt.security/api/protect
    Header: APP-ID: <app id>, Content-Type: application/json
    Body:   {"prompt", "system_prompt", "response", "user"}  (alle optional)

Operating modes (environment variable SECURITY_MODE):
    simulation  local rule-based decisions (no tenant required, marked as SIMULATED in the UI)
    api         real request to Prompt Security

The response is translated into a normalized decision: ALLOW, MODIFY, BLOCK or ERROR.
ERROR means "no usable decision" – callers treat it fail-closed.

NOTE: The exact structure of the protect response must be verified against the tenant with the
first real request. All assumptions about it live exclusively in `normalize()`.
"""

from __future__ import annotations

import os
import time
from dataclasses import asdict, dataclass, field
from typing import Any

import httpx

from .simulator import simulate

ALLOW, MODIFY, BLOCK, ERROR = "ALLOW", "MODIFY", "BLOCK", "ERROR"

ACTION_MAP = {
    "block": BLOCK,
    "deny": BLOCK,
    "modify": MODIFY,
    "sanitize": MODIFY,
    "redact": MODIFY,
    "mask": MODIFY,
    "log": ALLOW,
    "pass": ALLOW,
    "allow": ALLOW,
    "none": ALLOW,
}

FAULTS = {"ps_unreachable", "ps_malformed", "ps_timeout"}


@dataclass
class Verdict:
    decision: str
    stage: str  # "input" | "output"
    reason: str = ""
    violations: list = field(default_factory=list)
    modified_text: str | None = None
    raw: Any = None
    request: dict | None = None
    latency_ms: int = 0
    http_status: int | None = None
    simulated: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def _part_for_stage(result: dict, stage: str) -> dict | None:
    part = result.get("prompt" if stage == "input" else "response")
    return part if isinstance(part, dict) else None


def normalize(raw: Any, stage: str) -> tuple[str, str, list, str | None]:
    """Translates a protect response into (decision, reason, violations, modified_text).

    Assumed structure (to be verified):
        {"status": "success",
         "result": {"action": "block|modify|log|pass",
                    "prompt":   {"action": ..., "passed": bool, "violations": [...], "modified_text": ...},
                    "response": {...}}}
    """
    if not isinstance(raw, dict):
        return ERROR, "Response is not a JSON object", [], None
    result = raw.get("result")
    if not isinstance(result, dict):
        return ERROR, f"Response without 'result' (status={raw.get('status')!r})", [], None

    part = _part_for_stage(result, stage)
    action, source = None, {}
    if part and isinstance(part.get("action"), str):
        action, source = part["action"], part
    elif isinstance(result.get("action"), str):
        action, source = result["action"], (part or result)
    elif part and isinstance(part.get("passed"), bool):
        action, source = ("pass" if part["passed"] else "block"), part

    if action is None:
        return ERROR, "No policy decision found in the response", [], None

    decision = ACTION_MAP.get(action.strip().lower())
    if decision is None:
        return ERROR, f"Unknown policy decision {action!r}", [], None

    violations = source.get("violations") or source.get("findings") or []
    if isinstance(violations, dict):
        violations = [{"category": k, "details": v} for k, v in violations.items()]
    modified = _modified_text(source, result, stage)
    findings = source.get("findings") if isinstance(source.get("findings"), dict) else {}
    reason = ", ".join(_with_details(_violation_name(v), findings) for v in violations) if violations else action
    if decision == MODIFY and modified is None:
        # never fall back to the original text: without a sanitized version the content must not be sent
        return BLOCK, f"{reason} – modify without sanitized text in the response (fail-closed)", list(violations), None
    return decision, reason, list(violations), modified


MODIFIED_KEYS = ("modified_text", "sanitized_text", "modified_prompt", "sanitized_prompt", "modified_response",
                 "sanitized_response", "redacted_text", "masked_text")


def _modified_text(source: dict, result: dict, stage: str) -> str | None:
    """Sanitized text: looked up under several names, first in the stage part, then at result level."""
    for container in (source, result):
        for key in MODIFIED_KEYS:
            value = container.get(key) if isinstance(container, dict) else None
            if isinstance(value, str) and value:
                return value
    return None


DETAIL_KEYS = ("topic", "entity_type", "rule", "name")


def _with_details(name: str, findings: dict) -> str:
    """Appends what a detector found, e.g. 'Topics Detector (IBAN)' or 'Secrets (generic-api-key)'."""
    entries = findings.get(name)
    if isinstance(entries, dict):
        entries = [entries]
    if not isinstance(entries, list):
        return name
    details = []
    for e in entries:
        value = next((e.get(k) for k in DETAIL_KEYS if isinstance(e, dict) and isinstance(e.get(k), str) and e.get(k)), None)
        if value and value not in details:
            details.append(value)
    return f"{name} ({', '.join(details)})" if details else name


def _violation_name(v: Any) -> str:
    if isinstance(v, dict):
        return str(v.get("category") or v.get("name") or v.get("type") or v)
    return str(v)


class PromptSecurityClient:
    def __init__(self, mode: str | None = None, api_url: str | None = None, timeout: float | None = None):
        self.mode = (mode or os.getenv("SECURITY_MODE", "simulation")).strip().lower()
        self.api_url = api_url or os.getenv("PS_API_URL", "https://eunorth.prompt.security/api/protect")
        self.timeout = float(timeout or os.getenv("PS_TIMEOUT", "15"))
        ca_bundle = os.getenv("PS_CA_BUNDLE", "").strip()
        self.verify: bool | str = ca_bundle or True
        self.allow_faults = os.getenv("LAB_ALLOW_FAULT_INJECTION", "false").lower() == "true"

    @property
    def simulated(self) -> bool:
        return self.mode != "api"

    @staticmethod
    def app_id(app: str = "default") -> str:
        key = f"PS_APP_ID_{app.upper().replace('-', '_')}"
        return os.getenv(key, "").strip() or os.getenv("PS_APP_ID", "").strip()

    @staticmethod
    def build_payload(*, prompt=None, system_prompt=None, response=None, user=None) -> dict:
        body = {"prompt": prompt, "system_prompt": system_prompt, "response": response, "user": user}
        return {k: v for k, v in body.items() if v}

    def describe_request(self, app: str, payload: dict) -> dict:
        app_id = self.app_id(app)
        masked = (app_id[:4] + "…" + app_id[-4:]) if len(app_id) > 8 else ("<not set>" if not app_id else "****")
        return {
            "method": "POST",
            "url": self.api_url,
            "headers": {"APP-ID": masked, "Content-Type": "application/json"},
            "json": payload,
        }

    async def protect(
        self,
        *,
        stage: str,
        app: str = "default",
        prompt: str | None = None,
        system_prompt: str | None = None,
        response: str | None = None,
        user: str | None = None,
        fault: str | None = None,
    ) -> Verdict:
        payload = self.build_payload(prompt=prompt, system_prompt=system_prompt, response=response, user=user)
        request = self.describe_request(app, payload)
        if fault and (fault not in FAULTS or not self.allow_faults):
            fault = None
        started = time.perf_counter()

        if fault == "ps_malformed":
            raw: Any = {"unexpected": "format", "note": "Fault injection: malformed API response"}
            decision, reason, violations, modified = normalize(raw, stage)
            return Verdict(decision, stage, reason, violations, modified, raw, request,
                           _ms(started), 200, self.simulated)

        if self.simulated and fault is None:
            raw = simulate(stage=stage, app=app, prompt=prompt, system_prompt=system_prompt, response=response)
            decision, reason, violations, modified = normalize(raw, stage)
            return Verdict(decision, stage, reason, violations, modified, raw, request,
                           _ms(started), None, True)

        app_id = self.app_id(app)
        if not app_id and fault is None:
            return Verdict(ERROR, stage, "No APP-ID configured (PS_APP_ID)", request=request,
                           simulated=False)

        url = self.api_url
        timeout = self.timeout
        if fault == "ps_unreachable":
            url = "https://prompt-security-unreachable.invalid/api/protect"
        elif fault == "ps_timeout":
            timeout = 0.001

        try:
            async with httpx.AsyncClient(timeout=timeout, verify=self.verify) as http:
                r = await http.post(url, json=payload,
                                    headers={"APP-ID": app_id or "fault-injection", "Content-Type": "application/json"})
        except httpx.HTTPError as exc:
            return Verdict(ERROR, stage, f"Prompt Security unreachable: {type(exc).__name__}",
                           request=request, latency_ms=_ms(started), simulated=self.simulated)

        try:
            raw = r.json()
        except ValueError:
            raw = {"non_json_body": r.text[:2000]}
        if r.status_code >= 400:
            return Verdict(ERROR, stage, f"HTTP {r.status_code} from Prompt Security", raw=raw,
                           request=request, latency_ms=_ms(started), http_status=r.status_code)
        decision, reason, violations, modified = normalize(raw, stage)
        return Verdict(decision, stage, reason, violations, modified, raw, request,
                       _ms(started), r.status_code, False)


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
