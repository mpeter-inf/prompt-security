"""Classic, deterministic secret scanning (a gitleaks-style pipeline step).

It reports findings but – like many real pipelines – does NOT stop the AI review step from
sending the code to an LLM. That gap is what the Prompt Security check closes.
"""

from __future__ import annotations

import re

RULES = {
    "Generic API key": r"(?i)\b\w*(?:api[_-]?key|token|secret)\w*\s*[:=]\s*['\"]?[A-Za-z0-9_\-/+]{20,}",
    "AWS access key": r"\bAKIA[0-9A-Z]{16}\b",
    "Password assignment": r"(?i)\b\w*(?:password|passwd|pwd)\w*\s*[:=]\s*['\"]?[^\s'\"]{6,}",
    "Connection string with credentials": r"\b\w+://[^\s:/]+:[^\s@/]+@[\w.-]+",
    "Private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "JSON Web Token": r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}",
}


def scan(text: str) -> list[dict]:
    findings = []
    for line_no, line in enumerate(text.splitlines(), 1):
        for rule, pattern in RULES.items():
            m = re.search(pattern, line)
            if m:
                value = m.group(0)
                findings.append({"rule": rule, "line": line_no, "match": value[:6] + "…" if len(value) > 6 else value})
    return findings
