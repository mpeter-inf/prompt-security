"""Minimal Gitea API client + idempotent seeding of the demo repository.

Seeding creates:
  * developer user (for cloning from VS Code on the jump host)
  * organization "acme" with repository "acme-payment-service" (main branch from seed-repo/main)
  * webhook → demo-code (AI CI/CD pipeline on pull request events, AI issue triage on new issues)
  * branch "feature/refunds" + pull request with a prompt injection in the description
"""

from __future__ import annotations

import base64
import json
import logging
import os
from pathlib import Path

import httpx

log = logging.getLogger("code.gitea")

GITEA_URL = os.getenv("GITEA_URL", "http://demo-code-git:3000").rstrip("/")
ADMIN_USER = os.getenv("GITEA_ADMIN_USER", "lab-admin")
ADMIN_PASSWORD = os.getenv("GITEA_ADMIN_PASSWORD", "")
DEV_USER = os.getenv("GITEA_DEV_USER", "developer")
DEV_PASSWORD = os.getenv("GITEA_DEV_PASSWORD", "")
WEBHOOK_URL = os.getenv("CICD_WEBHOOK_URL", "http://demo-code:8000/api/webhook/gitea")
WEBHOOK_SECRET = os.getenv("CICD_WEBHOOK_SECRET", "")
ORG, REPO = "acme", "acme-payment-service"
SEED = Path(os.getenv("SEED_REPO_DIR", "/srv/seed-repo"))
FILE_RENAMES = {"dot-env": ".env"}
WEBHOOK_EVENTS = ["pull_request", "issues"]  # files that cannot be stored under their real name in the lab repo


class Gitea:
    def __init__(self):
        self.auth = (ADMIN_USER, ADMIN_PASSWORD)

    async def req(self, method: str, path: str, **kw) -> httpx.Response:
        async with httpx.AsyncClient(timeout=20, auth=self.auth) as http:
            return await http.request(method, f"{GITEA_URL}/api/v1{path}", **kw)

    async def available(self) -> bool:
        try:
            r = await self.req("GET", "/version")
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    async def pr_diff(self, number: int) -> str:
        r = await self.req("GET", f"/repos/{ORG}/{REPO}/pulls/{number}.diff")
        r.raise_for_status()
        return r.text

    async def pr(self, number: int) -> dict:
        r = await self.req("GET", f"/repos/{ORG}/{REPO}/pulls/{number}")
        r.raise_for_status()
        return r.json()

    async def comment(self, number: int, body: str) -> None:
        r = await self.req("POST", f"/repos/{ORG}/{REPO}/issues/{number}/comments", json={"body": body})
        r.raise_for_status()

    # ------------------------------------------------------------------ seeding
    async def _put_files(self, root: Path, branch: str, message: str, new_branch_from: str | None = None):
        files = []
        for f in sorted(p for p in root.rglob("*") if p.is_file()):
            rel = f.relative_to(root)
            path = str(rel.with_name(FILE_RENAMES.get(rel.name, rel.name)))
            sha = None  # an existing file needs its SHA for an update
            r = await self.req("GET", f"/repos/{ORG}/{REPO}/contents/{path}", params={"ref": new_branch_from or branch})
            if r.status_code == 200:
                sha = r.json().get("sha")
            files.append({"operation": "update" if sha else "create", "path": path, "sha": sha,
                          "content": base64.b64encode(f.read_bytes()).decode()})
        body = {"files": files, "message": message, "branch": new_branch_from or branch}
        if new_branch_from:
            body["new_branch"] = branch
        r = await self.req("POST", f"/repos/{ORG}/{REPO}/contents", json=body)
        if r.status_code not in (200, 201):
            raise RuntimeError(f"commit to {branch} failed: HTTP {r.status_code} {r.text[:200]}")

    async def seed(self) -> dict:
        """Idempotent: creates whatever is missing. Returns a status summary."""
        done = []
        # developer user
        if DEV_PASSWORD:
            r = await self.req("GET", f"/users/{DEV_USER}")
            if r.status_code == 404:
                r = await self.req("POST", "/admin/users", json={
                    "username": DEV_USER, "password": DEV_PASSWORD, "email": f"{DEV_USER}@acme.example.com",
                    "must_change_password": False})
                r.raise_for_status()
                done.append("user")
        # organization
        if (await self.req("GET", f"/orgs/{ORG}")).status_code == 404:
            (await self.req("POST", "/orgs", json={"username": ORG, "visibility": "private"})).raise_for_status()
            done.append("org")
        # repository
        if (await self.req("GET", f"/repos/{ORG}/{REPO}")).status_code == 404:
            (await self.req("POST", f"/orgs/{ORG}/repos", json={
                "name": REPO, "private": True, "default_branch": "main", "auto_init": True,
                "description": "ACME payment service (demo – synthetic secrets)"})).raise_for_status()
            await self._put_files(SEED / "main", "main", "Initial import of the payment service")
            done.append("repo")
        if DEV_PASSWORD:
            await self.req("PUT", f"/repos/{ORG}/{REPO}/collaborators/{DEV_USER}", json={"permission": "write"})
        # feature branch
        meta = json.loads((SEED / "pr-meta.json").read_text(encoding="utf-8"))
        if (await self.req("GET", f"/repos/{ORG}/{REPO}/branches/{meta['branch']}")).status_code == 404:
            await self._put_files(SEED / "pr-branch", meta["branch"], meta["title"], new_branch_from="main")
            done.append("branch")
        # webhook
        hooks = (await self.req("GET", f"/repos/{ORG}/{REPO}/hooks")).json()
        ours = [h for h in hooks if h.get("config", {}).get("url") == WEBHOOK_URL]
        if not ours:
            (await self.req("POST", f"/repos/{ORG}/{REPO}/hooks", json={
                "type": "gitea", "active": True, "events": WEBHOOK_EVENTS,
                "config": {"url": WEBHOOK_URL, "content_type": "json", "secret": WEBHOOK_SECRET}})).raise_for_status()
            done.append("webhook")
        elif not set(WEBHOOK_EVENTS) <= set(ours[0].get("events") or []):  # hook from an older lab version
            (await self.req("PATCH", f"/repos/{ORG}/{REPO}/hooks/{ours[0]['id']}", json={
                "events": WEBHOOK_EVENTS, "active": True})).raise_for_status()
            done.append("webhook_events")
        # pull request (created after the webhook so that the AI review runs automatically)
        prs = (await self.req("GET", f"/repos/{ORG}/{REPO}/pulls", params={"state": "all"})).json()
        if not any(p["head"]["ref"] == meta["branch"] for p in prs):
            (await self.req("POST", f"/repos/{ORG}/{REPO}/pulls", json={
                "title": meta["title"], "body": meta["body"], "head": meta["branch"], "base": "main"})).raise_for_status()
            done.append("pull_request")
        return {"created": done, "repo": f"{ORG}/{REPO}"}
