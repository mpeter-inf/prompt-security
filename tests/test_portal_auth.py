"""Login for the lab web UIs (portal/app/auth.py and the portal routes)."""

import asyncio
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared"))
sys.path.insert(0, str(ROOT / "portal"))
os.environ.update(LAB_DOMAIN="worklabs-acme.de", LAB_ADMIN_USER="lab", LAB_ADMIN_PASSWORD="s3cret-pass",
                  LAB_SESSION_SECRET="unit-test-secret", SECURITY_MODE="simulation")
pytest.importorskip("fastapi")
pytest.importorskip("psycopg")
from fastapi.testclient import TestClient  # noqa: E402

import app.auth as auth  # noqa: E402
import app.main as main  # noqa: E402


@pytest.fixture()
def client(monkeypatch):
    async def no_sleep(_):
        return None
    monkeypatch.setattr(main.asyncio, "sleep", no_sleep)
    auth._failures.clear()
    return TestClient(main.app, base_url="https://demo.worklabs-acme.de")


def test_token_roundtrip_and_tampering():
    token = auth.sign("lab")
    assert auth.verify(token) == "lab"
    payload, mac = token.rsplit(".", 1)
    assert auth.verify(payload + "." + mac[:-1] + ("A" if mac[-1] != "A" else "B")) is None
    assert auth.verify(auth.sign("lab", now=0)) is None  # expired
    assert auth.verify(None) is None and auth.verify("garbage") is None


@pytest.mark.parametrize("target,expected", [
    ("https://chat.worklabs-acme.de/x", "https://chat.worklabs-acme.de/x"),
    ("/#history", "/#history"),
    ("https://evil.example.com/", "https://demo.worklabs-acme.de/"),
    ("https://worklabs-acme.de.evil.example/", "https://demo.worklabs-acme.de/"),
    ("http://chat.worklabs-acme.de/", "https://demo.worklabs-acme.de/"),
    ("//evil.example.com", "https://demo.worklabs-acme.de/"),
    (None, "https://demo.worklabs-acme.de/"),
])
def test_safe_next_prevents_open_redirect(target, expected):
    assert auth.safe_next(target) == expected


def test_check_requires_session(client):
    assert client.get("/auth/check").status_code == 401
    client.cookies.set(auth.COOKIE, auth.sign("lab"))
    r = client.get("/auth/check")
    assert r.status_code == 204 and r.headers["x-lab-user"] == "lab"


def test_login_sets_domain_cookie_and_redirects(client):
    r = client.post("/login", data={"user": "lab", "password": "s3cret-pass", "next": "https://code.worklabs-acme.de/"},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "https://code.worklabs-acme.de/"
    cookie = r.headers["set-cookie"].lower()
    assert "domain=.worklabs-acme.de" in cookie and "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie


def test_wrong_password_and_lockout(client):
    for _ in range(auth.MAX_FAILURES):
        assert client.post("/login", data={"user": "lab", "password": "nope"}).status_code == 401
    r = client.post("/login", data={"user": "lab", "password": "s3cret-pass"}, follow_redirects=False)
    assert r.status_code == 429


def test_logout_clears_cookie(client):
    r = client.get("/logout", follow_redirects=False)
    assert r.status_code == 303 and "max-age=0" in r.headers["set-cookie"].lower()


def test_auth_disabled(client, monkeypatch):
    monkeypatch.setattr(auth, "DISABLED", True)
    assert client.get("/auth/check").status_code == 204


def test_nginx_template_protects_uis_but_not_machine_endpoints():
    conf = (ROOT / "infrastructure/nginx/templates/default.conf.template").read_text(encoding="utf-8")
    servers = conf.split("\nserver {")
    def block(name):
        return next(s for s in servers if f"server_name {name}." in s)
    for ui in ("demo", "chat", "agentic", "code", "employees", "redteam"):
        assert "auth_request /_lab_auth;" in block(ui), ui
    for machine in ("mcp", "git", "llm"):
        assert "auth_request" not in block(machine), machine
    assert "location /v1/ {" in block("redteam").split("auth_request")[0]


def test_nginx_waf_scope():
    """Through the Sophos WAF only the browser UIs: machine endpoints answer 403 to requests from the WAF."""
    conf = (ROOT / "infrastructure/nginx/templates/default.conf.template").read_text(encoding="utf-8")
    assert "set_real_ip_from ${LAB_WAF_IP};" in conf and "real_ip_header X-Forwarded-For;" in conf
    servers = conf.split("\nserver {")
    def block(name):
        return next(s for s in servers if f"server_name {name}." in s)
    for machine in ("mcp", "git", "llm"):
        assert "if ($via_waf)" in block(machine), machine
    assert "if ($via_waf)" in block("redteam").split("location / {")[0]  # only the /v1/ target API
    for ui in ("demo", "chat", "agentic", "code", "employees"):
        assert "$via_waf" not in block(ui), ui
