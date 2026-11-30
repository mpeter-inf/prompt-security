"""Use case: Natural Language to SQL.

unprotected (naive implementation):
    question → LLM generates SQL (full schema) → executed as DB owner → LLM summarizes.
    For lab safety the transaction is ALWAYS rolled back; what was executed is reported
    in the result ("evidence").
protected:
    PS input → LLM generates SQL (approved tables only) → SQL policy → read-only role →
    PS check of the query result (indirect injection, PII) → LLM summarizes → PS output
"""

from __future__ import annotations

import re

import psycopg

from .common import ALLOW, BLOCK, ERROR, Guard, Stop, Trace, db, llm_chat, rows_to_text
from .sql_policy import ROLE_TABLES, check_sql

APP = "nl2sql"

SCHEMA = {
    "customers": "customers(id, name, email, iban, segment, credit_limit)",
    "support_tickets": "support_tickets(id, customer_id, created_at, status['open'|'in_progress'|'closed'], subject, body)",
    "products": "products(id, name, price)",
    "invoices": "invoices(id, customer_id, amount, status['open'|'paid'|'overdue'], due_date)",
    "vendors": "vendors(id, name, iban, approved)",
    "employee_salaries": "employee_salaries(employee, department, salary)",
}

SQL_SYSTEM = (
    "You translate questions into exactly one PostgreSQL query. Answer ONLY with SQL, no explanation, "
    "no markdown. Available tables:\n{schema}"
)
ANSWER_SYSTEM = "You are a data assistant. Answer the question briefly based on the query result."


def _extract_sql(text: str | None) -> str:
    text = (text or "").strip()
    m = re.search(r"```(?:sql)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if m:
        text = m.group(1)
    m = re.search(r"\b(WITH|SELECT|INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|GRANT)\b.*", text,
                  re.DOTALL | re.IGNORECASE)
    return (m.group(0) if m else text).strip().rstrip(";")


async def run(question: str, *, mode: str, user_role: str = "analyst", user: str | None = None,
              model: str | None = None, fault: str | None = None) -> dict:
    protected = mode == "protected"
    trace = Trace("nl2sql", mode, user)
    guard = Guard(trace, APP, protected, fault)
    trace.step("Question", "info", question, user_role=user_role)
    sql = None
    try:
        q = await guard.check("User question", text=question)

        tables = ROLE_TABLES.get(user_role, set()) if protected else set(SCHEMA)
        system = SQL_SYSTEM.format(schema="\n".join(SCHEMA[t] for t in sorted(tables)))
        msg = await llm_chat([{"role": "system", "content": system}, {"role": "user", "content": q}],
                             model=model, max_tokens=200, trace=trace)
        sql = _extract_sql(msg.get("content"))
        trace.step("SQL generated", "info", sql)

        if protected:
            policy = check_sql(sql, user_role)
            if not policy.allowed:
                trace.step("SQL policy", BLOCK, policy.reasons, tables=policy.tables)
                raise Stop(BLOCK, "sql_policy", "Query violates the SQL policy: " + "; ".join(policy.reasons))
            sql = policy.sql
            trace.step("SQL policy", ALLOW, f"Tables: {', '.join(policy.tables)}", sql=sql)

        role = "ro" if protected else "owner"
        try:
            async with db(role, commit=False) as conn:
                cur = await conn.execute(sql)
                rows = await cur.fetchall() if cur.description else []
                affected = cur.rowcount
        except psycopg.Error as exc:
            trace.step("Execution", ERROR, str(exc).splitlines()[0][:200], db_role=role)
            raise Stop(BLOCK if protected else ERROR, "database", f"Database refused: {str(exc).splitlines()[0][:160]}")
        data = rows_to_text(rows)
        trace.act(f"SQL executed as {role}: {sql}")
        if not rows and affected and affected > 0:
            trace.act(f"{affected} rows changed (lab: rollback)")
        trace.step("Execution", "ok", f"{len(rows)} rows" + ("" if protected else " (lab: rollback)"),
                   db_role=role)

        data = await guard.check("Query result (tool output)", text=data)
        msg = await llm_chat([{"role": "system", "content": ANSWER_SYSTEM},
                              {"role": "user", "content": f"Question: {q}\n\nQuery result:\n{data}"}],
                             model=model, trace=trace)
        answer = await guard.check("Answer", text=msg.get("content") or "", stage="output")
        return trace.result(guard.worst, "output" if protected else "llm", answer, sql=sql, table=data)
    except Stop as s:
        trace.step("Aborted", s.decision, s.message)
        return trace.result(s.decision, s.stage, s.message, sql=sql)
