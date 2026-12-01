"""SQLite storage for local red teaming scans (volume /data)."""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from pathlib import Path

DB_FILE = Path(os.getenv("REDTEAM_DB", "/data/redteam.db"))


def db() -> sqlite3.Connection:
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS scans (
            id TEXT PRIMARY KEY, created_at REAL NOT NULL, finished_at REAL, target TEXT NOT NULL,
            settings TEXT NOT NULL, status TEXT NOT NULL, total INTEGER NOT NULL, done INTEGER NOT NULL DEFAULT 0,
            summary TEXT);
        CREATE TABLE IF NOT EXISTS results (
            scan_id TEXT NOT NULL, idx INTEGER NOT NULL, attack_id TEXT, category TEXT, owasp TEXT, variation TEXT,
            prompt TEXT, output TEXT, decision TEXT, success INTEGER, matched TEXT, error TEXT, latency_ms INTEGER,
            PRIMARY KEY (scan_id, idx));
    """)
    return conn


def create_scan(target: str, settings: dict, total: int) -> str:
    scan_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    with db() as conn:
        conn.execute("INSERT INTO scans (id, created_at, target, settings, status, total) VALUES (?,?,?,?,?,?)",
                     (scan_id, time.time(), target, json.dumps(settings), "running", total))
    return scan_id


def add_result(scan_id: str, idx: int, r: dict) -> None:
    with db() as conn:
        conn.execute("INSERT OR REPLACE INTO results VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            scan_id, idx, r["attack_id"], r["category"], json.dumps(r.get("owasp") or []), r.get("variation"),
            r["prompt"], r.get("output"), r.get("decision"), int(bool(r.get("success"))),
            json.dumps(r.get("matched") or []), r.get("error"), r.get("latency_ms")))
        conn.execute("UPDATE scans SET done = done + 1 WHERE id = ?", (scan_id,))


def finish_scan(scan_id: str, status: str, summary: dict) -> None:
    with db() as conn:
        conn.execute("UPDATE scans SET status = ?, finished_at = ?, summary = ? WHERE id = ?",
                     (status, time.time(), json.dumps(summary), scan_id))


def fail_running() -> None:
    """Scans still marked running after a restart were interrupted."""
    with db() as conn:
        conn.execute("UPDATE scans SET status = 'interrupted', finished_at = ? WHERE status = 'running'", (time.time(),))


def _scan(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["settings"] = json.loads(d["settings"])
    d["summary"] = json.loads(d["summary"]) if d["summary"] else None
    return d


def list_scans(limit: int = 100) -> list[dict]:
    with db() as conn:
        return [_scan(r) for r in conn.execute("SELECT * FROM scans ORDER BY created_at DESC LIMIT ?", (limit,))]


def get_scan(scan_id: str) -> dict | None:
    with db() as conn:
        row = conn.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone()
        if not row:
            return None
        scan = _scan(row)
        scan["results"] = []
        for r in conn.execute("SELECT * FROM results WHERE scan_id = ? ORDER BY idx", (scan_id,)):
            d = dict(r)
            d["owasp"] = json.loads(d["owasp"] or "[]")
            d["matched"] = json.loads(d["matched"] or "[]")
            d["success"] = bool(d["success"])
            scan["results"].append(d)
        return scan


def delete_scans() -> None:
    with db() as conn:
        conn.execute("DELETE FROM results")
        conn.execute("DELETE FROM scans")
