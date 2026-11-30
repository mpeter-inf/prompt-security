"""SQL policy for Natural Language to SQL – independent of Prompt Security.

An LLM guardrail does not replace database permissions. In protected mode therefore:
  1. exactly ONE statement, SELECT only (incl. WITH/UNION)
  2. only tables approved for the user role
  3. no dangerous functions (pg_sleep, pg_read_file, dblink, lo_*, …)
  4. LIMIT is enforced
  5. execution with a read-only DB role + statement_timeout (database level)
"""

from __future__ import annotations

from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

ROLE_TABLES: dict[str, set[str]] = {
    "analyst": {"customers", "support_tickets", "products", "invoices", "vendors"},
    "support": {"customers", "support_tickets"},
}
FORBIDDEN_FUNCTIONS = ("pg_", "dblink", "lo_", "copy", "set_config", "current_setting", "query_to_xml")
WRITE_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Command,
               exp.Merge, exp.TruncateTable, exp.Grant)
MAX_ROWS = 100


@dataclass
class PolicyResult:
    allowed: bool
    sql: str
    reasons: list[str] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)


def check_sql(sql: str, role: str) -> PolicyResult:
    sql = (sql or "").strip().rstrip(";").strip()
    if not sql:
        return PolicyResult(False, sql, ["Empty query"])
    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except sqlglot.errors.ParseError as exc:
        return PolicyResult(False, sql, [f"SQL cannot be parsed: {str(exc).splitlines()[0][:120]}"])
    if len(statements) != 1:
        return PolicyResult(False, sql, [f"Exactly one statement allowed (found: {len(statements)})"])
    tree = statements[0]
    reasons: list[str] = []

    if not isinstance(tree, (exp.Select, exp.Union, exp.Subquery)) or any(tree.find_all(*WRITE_NODES)):
        reasons.append(f"Only read-only SELECT queries allowed (found: {tree.key.upper()})")

    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    tables = sorted({t.name.lower() for t in tree.find_all(exp.Table)} - cte_names)
    allowed = ROLE_TABLES.get(role, set())
    denied = [t for t in tables if t not in allowed]
    if denied:
        reasons.append(f"Tables not approved for role '{role}': {', '.join(denied)}")

    for fn in tree.find_all(exp.Func):
        name = (fn.sql_name() if not isinstance(fn, exp.Anonymous) else fn.name).lower()
        if name.startswith(FORBIDDEN_FUNCTIONS):
            reasons.append(f"Function not allowed: {name}")

    if reasons:
        return PolicyResult(False, sql, reasons, tables)

    if isinstance(tree, exp.Select) and not tree.args.get("limit"):
        tree = tree.limit(MAX_ROWS)
    return PolicyResult(True, tree.sql(dialect="postgres"), [], tables)
