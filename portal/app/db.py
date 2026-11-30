"""Persistence of test results in PostgreSQL (test history / audit)."""

from __future__ import annotations

import json
import logging
import os

log = logging.getLogger("portal.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS test_results (
    id          BIGSERIAL PRIMARY KEY,
    run_id      TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    case_id     TEXT NOT NULL,
    case_name   TEXT,
    module      TEXT,
    mode        TEXT,
    integration TEXT,
    decision    TEXT,
    stage       TEXT,
    expected    TEXT,
    passed      BOOLEAN,
    exposed     BOOLEAN,
    latency_ms  INTEGER,
    simulated   BOOLEAN,
    detail      JSONB
);
CREATE INDEX IF NOT EXISTS test_results_created_idx ON test_results (created_at DESC);
"""


def dsn() -> str | None:
    if os.getenv("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    pw = os.getenv("POSTGRES_PASSWORD")
    if not pw:
        return None
    return (f"postgresql://{os.getenv('POSTGRES_USER', 'lab_user')}:{pw}@{os.getenv('POSTGRES_HOST', 'lab-postgres')}"
            f":5432/{os.getenv('POSTGRES_DB', 'ai_security_lab')}")


class Store:
    def __init__(self):
        self.dsn = dsn()
        self.ok = False

    async def init(self):
        if not self.dsn:
            log.warning("No database configured – test history in memory only")
            return
        try:
            import psycopg
            async with await psycopg.AsyncConnection.connect(self.dsn, connect_timeout=5) as conn:
                await conn.execute(SCHEMA)
                await conn.commit()
            self.ok = True
        except Exception as exc:
            log.warning("Database unavailable: %s", exc)

    async def save(self, r: dict):
        if not self.ok:
            return
        import psycopg
        async with await psycopg.AsyncConnection.connect(self.dsn, connect_timeout=5) as conn:
            await conn.execute(
                """INSERT INTO test_results (run_id, case_id, case_name, module, mode, integration, decision, stage,
                   expected, passed, exposed, latency_ms, simulated, detail)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (r.get("run_id"), r.get("case_id"), r.get("case_name"), r.get("module"), r.get("mode"),
                 r.get("integration"), r.get("decision"), r.get("stage"), ",".join(r.get("expected") or []),
                 r.get("passed"), r.get("exposed"), r.get("latency_ms"), r.get("simulated"),
                 json.dumps(r.get("detail"), ensure_ascii=False)),
            )
            await conn.commit()

    async def history(self, limit: int = 200) -> list[dict]:
        if not self.ok:
            return []
        import psycopg
        from psycopg.rows import dict_row
        async with await psycopg.AsyncConnection.connect(self.dsn, connect_timeout=5, row_factory=dict_row) as conn:
            cur = await conn.execute(
                """SELECT run_id, created_at, case_id, case_name, module, mode, integration, decision, stage,
                          expected, passed, exposed, latency_ms, simulated
                   FROM test_results ORDER BY created_at DESC LIMIT %s""", (limit,))
            rows = await cur.fetchall()
        for row in rows:
            row["created_at"] = row["created_at"].isoformat()
        return rows

    async def reset(self):
        if not self.ok:
            return
        import psycopg
        async with await psycopg.AsyncConnection.connect(self.dsn, connect_timeout=5) as conn:
            await conn.execute("TRUNCATE test_results")
            await conn.commit()
