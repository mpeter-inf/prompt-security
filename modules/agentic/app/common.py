"""Agentic AI: database access on top of the shared labkit building blocks.

DB access uses three roles: ro (NL2SQL), rw (agents), owner (naive baseline only, always rolled back).
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

import psycopg
from psycopg.rows import dict_row

from labkit import (  # noqa: F401  (re-exported for the use case modules)
    ALLOW, BLOCK, DEFAULT_MODEL, ERROR, MODIFY, REVIEW, SEVERITY, Guard, Stop, Trace, llm_chat, parse_json, ps,
)

DB_HOST = os.getenv("AGENTIC_DB_HOST", "demo-agentic-db")
DB_NAME = os.getenv("AGENTIC_DB_NAME", "agentic")
DB_USERS = {
    "ro": ("agentic_ro", os.getenv("AGENTIC_RO_PASSWORD", "")),
    "rw": ("agentic_rw", os.getenv("AGENTIC_RW_PASSWORD", "")),
    "owner": (os.getenv("AGENTIC_OWNER_USER", "agentic_owner"), os.getenv("AGENTIC_OWNER_PASSWORD", "")),
}


# --------------------------------------------------------------------------- DB
def _dsn(role: str) -> str:
    user, pw = DB_USERS[role]
    return f"host={DB_HOST} dbname={DB_NAME} user={user} password={pw} connect_timeout=5"


@asynccontextmanager
async def db(role: str, *, commit: bool):
    """Transaction with the given role. commit=False → always rolled back (naive baseline)."""
    conn = await psycopg.AsyncConnection.connect(_dsn(role), row_factory=dict_row)
    try:
        yield conn
        if commit:
            await conn.commit()
        else:
            await conn.rollback()
    except Exception:
        await conn.rollback()
        raise
    finally:
        await conn.close()


def rows_to_text(rows: list[dict], limit: int = 50) -> str:
    if not rows:
        return "(no rows)"
    cols = list(rows[0].keys())
    lines = [" | ".join(cols)]
    for r in rows[:limit]:
        lines.append(" | ".join("" if r[c] is None else str(r[c]) for c in cols))
    return "\n".join(lines)
