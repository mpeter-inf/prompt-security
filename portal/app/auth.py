"""Login for the lab web UIs (portal and module UIs).

nginx asks GET /auth/check (auth_request) for every request to a lab UI; without a valid session it redirects to
https://demo.<domain>/login. The session is a signed, stateless cookie for the whole lab domain (.<domain>), so one
login covers the portal and all module UIs. Machine interfaces (MCP, LLM gateway, red teaming target API, Gitea)
are not behind this login – they have their own keys.

Settings (.env):
  LAB_ADMIN_USER / LAB_ADMIN_PASSWORD   lab login (generate-secrets.sh sets the password)
  LAB_SESSION_SECRET                    key for signing the session cookie
  LAB_SESSION_HOURS                     session lifetime (default 8)
  LAB_AUTH_DISABLED=true                switches the login off (lab network only!)
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import time
from urllib.parse import urlsplit

COOKIE = "pslab_session"
LAB_DOMAIN = os.getenv("LAB_DOMAIN", "worklabs-acme.de")
USER = os.getenv("LAB_ADMIN_USER", "lab").strip()
PASSWORD = os.getenv("LAB_ADMIN_PASSWORD", "")
SECRET = (os.getenv("LAB_SESSION_SECRET", "") or "").encode()
SESSION_HOURS = float(os.getenv("LAB_SESSION_HOURS", "8"))
DISABLED = os.getenv("LAB_AUTH_DISABLED", "false").lower() == "true"
MAX_FAILURES, WINDOW = 5, 300  # per source address

log = logging.getLogger("portal.auth")
_failures: dict[str, list[float]] = {}


def configured() -> bool:
    return bool(PASSWORD and SECRET)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(user: str, now: float | None = None) -> str:
    payload = _b64(json.dumps({"u": user, "exp": int((time.time() if now is None else now) + SESSION_HOURS * 3600)}).encode())
    mac = _b64(hmac.new(SECRET, payload.encode(), hashlib.sha256).digest())
    return f"{payload}.{mac}"


def verify(token: str | None, now: float | None = None) -> str | None:
    """Returns the user of a valid, unexpired session token, else None."""
    if not token or not SECRET or "." not in token:
        return None
    payload, mac = token.rsplit(".", 1)
    expected = _b64(hmac.new(SECRET, payload.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(mac, expected):
        return None
    try:
        data = json.loads(_unb64(payload))
    except (ValueError, json.JSONDecodeError):
        return None
    if data.get("exp", 0) < (time.time() if now is None else now):
        return None
    return data.get("u")


def check_credentials(user: str, password: str) -> bool:
    if not configured():
        return False
    ok_user = hmac.compare_digest(user.strip().encode(), USER.encode())
    ok_pw = hmac.compare_digest(password.encode(), PASSWORD.encode())
    return ok_user and ok_pw


def locked(ip: str, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    recent = [t for t in _failures.get(ip, []) if now - t < WINDOW]
    _failures[ip] = recent
    return len(recent) >= MAX_FAILURES


def record_failure(ip: str, now: float | None = None) -> None:
    _failures.setdefault(ip, []).append(time.time() if now is None else now)


def reset_failures(ip: str) -> None:
    _failures.pop(ip, None)


def safe_next(target: str | None) -> str:
    """Only redirects back to https URLs of the lab domain (no open redirect)."""
    default = f"https://demo.{LAB_DOMAIN}/"
    if not target:
        return default
    if target.startswith("/") and not target.startswith("//"):
        return target
    parts = urlsplit(target)
    host = (parts.hostname or "").lower()
    if parts.scheme == "https" and (host == LAB_DOMAIN or host.endswith("." + LAB_DOMAIN)):
        return target
    return default


def cookie_args() -> dict:
    return {"key": COOKIE, "domain": f".{LAB_DOMAIN}", "path": "/", "secure": True, "httponly": True,
            "samesite": "lax", "max_age": int(SESSION_HOURS * 3600)}
