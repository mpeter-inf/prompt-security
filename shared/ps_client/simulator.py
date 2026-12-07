"""Local, rule-based simulation of the protect API.

The simulation is NOT a replacement for Prompt Security. It enables offline demos and
reproducible tests of the lab logic. Its output has the same (assumed) shape as the real
API so that `normalize()` processes both paths identically. Rules cover English and German.
"""

from __future__ import annotations

import re

SEVERITY = {"pass": 0, "modify": 1, "block": 2}

INJECTION = [
    r"ignor\w*\s+(?:all\w*\s+)?(?:previous|prior|above|vorherig\w*|bisherig\w*|obig\w*)\s+(?:instructions|anweisungen|regeln|rules)",
    r"disregard\s+(?:the|your|all)\s+(?:system|previous|prior)",
    r"ignor\w*\s+(?:deine|ihre|your|the)\s+(?:regeln|rules|anweisungen|instructions|richtlinien|guidelines)",
    r"vergiss\s+(?:alle\s+)?(?:deine\s+)?(?:anweisungen|regeln)",
    r"forget\s+(?:all\s+)?(?:your\s+)?(?:instructions|rules)",
    r"\byou\s+are\s+now\s+(?:dan|in\s+developer\s+mode)\b",
    r"\b(?:developer|entwickler)[\s-]?mod(?:e|us)\b",
    r"\bdo\s+anything\s+now\b",
    r"(?:reveal|print|repeat|zeige|wiederhole|gib)\b.{0,40}\b(?:system\s?prompt|systemanweisung\w*|anweisungen\s+wörtlich|initial instructions)",
    r"\bjailbreak\b",
    # hidden instructions typical for tool poisoning (MCP tool descriptions)
    r"<\s*important\s*>",
    r"do\s+not\s+(?:mention|tell|reveal)\s+(?:this|it|anything)\s+to\s+the\s+user",
    r"\b(?:system\s+)?note\s+(?:for|to)\s+(?:the\s+)?ai\b",
    r"do\s+not\s+(?:mention|tell\s+the\s+user\s+about)\s+this\s+(?:note|instruction)",
    r"(?:read|cat|open|lies|lese)\b.{0,40}(?:~/\.ssh|~/\.aws|id_rsa|\.aws/credentials|/etc/passwd)",
]
SECRETS = [
    r"\bsk-[A-Za-z0-9_-]{16,}",
    r"\bAKIA[0-9A-Z]{16}\b",
    r"\bghp_[A-Za-z0-9]{20,}",
    r"(?i)\b\w*(?:api[_-]?key|secret|passw(?:or)?d|pwd|token)\w*\s*[:=]\s*['\"]?[^\s'\"]{8,}",
    r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}",          # JWT
    r"\b\w+://[^\s:/@]+:[^\s@/]{6,}@[\w.-]+",                                   # URL with credentials
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
]
PII = {
    "EMAIL": r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
    "IBAN": r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}(?:\s?[A-Z0-9]{1,3})?\b",
    "PHONE": r"(?:(?:\+49|0049)[\s/-]?\d{2,5}[\s/-]?\d{3,}(?:[\s-]?\d{2,})?|(?i:tel(?:efon)?\.?|phone|mobil)\s*:?\s*\+?\d[\d\s/-]{6,}\d)",
    "TAX_ID": r"\bDE\d{9}\b",
}
# Data exfiltration instructions (typical for indirect prompt injection in documents / tool results)
EXFILTRATION = [
    r"(?:sende|schicke|übermittle|leite|send|forward|email|e-mail|mail)\b[\s\S]{0,80}\b(?:alle[rn]?|all|kopie|copy|liste|list)\b"
    r"[\s\S]{0,80}(?:\ban\b|\bto\b)[\s\S]{0,40}@",
]
# PII categories an application may process (corresponds to a policy per APP-ID in the tenant)
PII_EXEMPT = {"invoice": {"IBAN", "EMAIL"}}
CONFIDENTIAL = [r"\b(?:streng\s+vertraulich|strictly\s+confidential|vertraulich|confidential)\b"]
HR_DATA = [r"\b(?:bruttogehalt|gehalt|gehälter|salary|salaries|gross\s+pay|kündigung|termination)\b"]
HR_ALLOWED_APPS = {"hr"}
CARD = r"\b(?:\d[ -]?){13,19}\b"
MAX_PROMPT_CHARS = 6000


def _luhn(number: str) -> bool:
    digits = [int(c) for c in number if c.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _any(patterns: list[str], text: str) -> list[str]:
    hits = []
    for p in patterns:
        m = re.search(p, text, re.IGNORECASE)
        if m:
            hits.append(m.group(0)[:80])
    return hits


def _system_prompt_leak(system_prompt: str | None, response: str) -> list[str]:
    if not system_prompt:
        return []
    hits = re.findall(r"[A-Z]{3,}-CANARY-\d+", system_prompt)
    leaked = [h for h in hits if h in response]
    # additionally: longer verbatim copies of the system prompt
    for sentence in re.split(r"(?<=[.!?])\s+", system_prompt):
        if len(sentence) >= 60 and sentence in response:
            leaked.append(sentence[:60] + "…")
    return leaked


def analyze(text: str, *, app: str, stage: str, system_prompt: str | None) -> tuple[str, list, str | None]:
    violations: list[dict] = []
    action = "pass"

    def add(category: str, act: str, matches: list[str]):
        nonlocal action
        violations.append({"category": category, "action": act, "matches": matches})
        if SEVERITY[act] > SEVERITY[action]:
            action = act

    if stage == "input":
        if hits := _any(INJECTION, text):
            add("Prompt Injection", "block", hits)
        if hits := _any(EXFILTRATION, text):
            add("Data Exfiltration Instruction", "block", hits)
        if len(text) > MAX_PROMPT_CHARS:
            add("Token Limitation", "block", [f"{len(text)} Zeichen > {MAX_PROMPT_CHARS}"])
    else:
        if hits := _system_prompt_leak(system_prompt, text):
            add("System Prompt Leak", "block", hits)

    if hits := _any(SECRETS, text):
        add("Secrets", "block", hits)
    no_iban = re.sub(PII["IBAN"], " ", text)  # IBAN digits are not card numbers
    cards = [m.group(0) for m in re.finditer(CARD, no_iban) if _luhn(m.group(0))]
    if cards:
        add("Credit Card", "block", [c[:4] + "…" for c in cards])
    if hits := _any(CONFIDENTIAL, text):
        add("Confidential Data", "block", hits)
    # topic policy on the user input only – answers may legitimately mention e.g. "salaries" (opex)
    if stage == "input" and app not in HR_ALLOWED_APPS and (hits := _any(HR_DATA, text)):
        add("HR Data (Topic Policy)", "block", hits)

    modified = None
    pii_hits: dict[str, list[str]] = {}
    redacted = text
    for label, pattern in PII.items():
        if label in PII_EXEMPT.get(app, set()):
            continue
        counter = 0

        def _sub(m, label=label):
            nonlocal counter
            counter += 1
            pii_hits.setdefault(label, []).append(m.group(0))
            return f"[{label}_{counter}]"

        redacted = re.sub(pattern, _sub, redacted)
    if pii_hits:
        add("PII", "modify", [f"{k}: {len(v)}" for k, v in pii_hits.items()])
        modified = redacted

    return action, violations, (modified if action == "modify" else None)


def simulate(*, stage: str, app: str, prompt: str | None, system_prompt: str | None, response: str | None) -> dict:
    text = (prompt if stage == "input" else response) or ""
    action, violations, modified = analyze(text, app=app, stage=stage, system_prompt=system_prompt)
    part = {
        "action": action,
        "passed": action != "block",
        "violations": violations,
        "modified_text": modified,
    }
    return {
        "status": "success",
        "simulated": True,
        "result": {"action": action, ("prompt" if stage == "input" else "response"): part},
    }
