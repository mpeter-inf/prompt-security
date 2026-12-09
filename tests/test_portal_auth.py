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
    for ui in ("demo", "chat", "agentic", "code", "employees", "redteam", "webui"):
        assert "auth_request /_lab_auth;" in block(ui), ui
    for machine in ("mcp", "git", "llm"):
        assert "auth_request" not in block(machine), machine
    assert "location /v1/ {" in block("redteam").split("auth_request")[0]


def test_nginx_webui_passes_lab_user_as_trusted_header():
    conf = (ROOT / "infrastructure/nginx/templates/default.conf.template").read_text(encoding="utf-8")
    webui = next(s for s in conf.split("\nserver {") if "server_name webui." in s)
    assert "auth_request_set $lab_user $upstream_http_x_lab_user;" in webui
    # header names must match WEBUI_AUTH_TRUSTED_*_HEADER in docker-compose.yml
    assert "proxy_set_header X-Lab-User       $lab_user;" in webui
    assert "proxy_set_header X-Lab-User-Email $lab_user@${LAB_DOMAIN};" in webui
    assert "$connection_upgrade" in webui and "map $http_upgrade $connection_upgrade" in conf
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "WEBUI_AUTH_TRUSTED_EMAIL_HEADER: X-Lab-User-Email" in compose
    assert 'ENABLE_SIGNUP: "true"' in compose   # trusted-header login creates accounts via signup
    assert 'ENABLE_PERSISTENT_CONFIG: "false"' in compose
    assert "OPENAI_API_BASE_URL: http://demo-llmgw:8000/v1" in compose


def test_openwebui_mcp_tool_servers():
    import json
    import yaml
    env = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]["openwebui"]["environment"]
    conns = json.loads(env["TOOL_SERVER_CONNECTIONS"].replace("${MCP_TOKEN:-}", ""))
    assert len(conns) == 10 and all(c["type"] == "mcp" and c["config"]["enable"] for c in conns)
    for c in conns:
        unprotected = c["url"].endswith("/unprotected")
        assert c["url"].startswith("http://demo-code:8000/mcp")
        # protected servers for every lab user, unprotected counterparts admin-only (empty grants)
        assert (c["config"]["access_grants"] == []) is unprotected
        assert c["headers"] == {"X-Lab-Client": "open-webui"}
    assert len({c["info"]["id"] for c in conns}) == 10
