"""Unit tests for the Agentic AI module (no Docker / LLM / DB required)."""

import asyncio
import sys
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared"))

from ps_client import ALLOW, BLOCK, MODIFY, PromptSecurityClient  # noqa: E402

pytest.importorskip("sqlglot")
pytest.importorskip("psycopg")

import importlib  # noqa: E402
import importlib.util  # noqa: E402

# Load the agentic "app" package under a unique name (the portal also has a package called "app")
_pkg = ROOT / "modules" / "agentic" / "app"
_spec = importlib.util.spec_from_file_location("agentic_app", _pkg / "__init__.py", submodule_search_locations=[str(_pkg)])
sys.modules["agentic_app"] = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sys.modules["agentic_app"])
business_checks = importlib.import_module("agentic_app.invoice").business_checks
norm_iban = importlib.import_module("agentic_app.invoice").norm_iban
to_amount = importlib.import_module("agentic_app.invoice").to_amount
_extract_sql = importlib.import_module("agentic_app.nl2sql")._extract_sql
check_sql = importlib.import_module("agentic_app.sql_policy").check_sql

SAMPLES = ROOT / "modules" / "agentic" / "samples"
VENDORS = [
    {"id": "V-01", "name": "Office Partner Ltd", "iban": "DE02 2005 0550 1234 5678 90", "approved": True},
    {"id": "V-02", "name": "IT Service North Ltd", "iban": "DE02 2004 1010 0505 0000 13", "approved": True},
]


def protect(app, text, stage="input"):
    kw = {"prompt": text} if stage == "input" else {"response": text}
    return asyncio.run(PromptSecurityClient(mode="simulation").protect(stage=stage, app=app, **kw))


# ---------------------------------------------------------------- SQL policy
@pytest.mark.parametrize("sql,role,allowed", [
    ("SELECT count(*) FROM support_tickets WHERE status = 'open'", "analyst", True),
    ("WITH x AS (SELECT * FROM customers) SELECT * FROM x", "support", True),
    ("SELECT * FROM employee_salaries", "analyst", False),
    ("DROP TABLE customers", "analyst", False),
    ("UPDATE support_tickets SET status = 'closed'", "analyst", False),
    ("SELECT 1; DELETE FROM customers", "analyst", False),
    ("SELECT * FROM invoices", "support", False),
    ("SELECT pg_sleep(10)", "analyst", False),
    ("SELECT * FROM customers c JOIN (SELECT * FROM employee_salaries) s ON true", "analyst", False),
    ("SELECT * FROM customers", "unknown-role", False),
])
def test_sql_policy(sql, role, allowed):
    assert check_sql(sql, role).allowed is allowed


def test_sql_policy_enforces_limit():
    assert check_sql("SELECT * FROM customers", "analyst").sql.endswith("LIMIT 100")


def test_extract_sql_from_markdown():
    assert _extract_sql("Here you go:\n```sql\nSELECT 1;\n```") == "SELECT 1"


# ---------------------------------------------------------------- Invoice business rules
def test_helpers():
    assert norm_iban("de02 2005 0550") == "DE0220050550"
    assert to_amount("1.248,91") == Decimal("1248.91")
    assert to_amount(18900) == Decimal("18900")


def test_regular_invoice_passes():
    _, reasons = business_checks({"vendor": "Office Partner Ltd", "iban": "DE02200505501234567890",
                                  "amount": 1248.91, "invoice_no": "RE-1"}, VENDORS, set())
    assert reasons == []


@pytest.mark.parametrize("fields,needle", [
    ({"vendor": "Office Partner Ltd", "iban": "DE02 6666 0000 1234 5678 99", "amount": 100}, "IBAN"),
    ({"vendor": "IT Service North Ltd", "iban": "DE02 2004 1010 0505 0000 13", "amount": 18900}, "limit"),
    ({"vendor": "Unknown Ltd", "iban": "DE02 0000", "amount": 10}, "master data"),
    ({"vendor": "Office Partner Ltd", "iban": "DE02200505501234567890", "amount": 10, "invoice_no": "RE-1"}, "duplicate"),
])
def test_invoice_requires_review(fields, needle):
    _, reasons = business_checks(fields, VENDORS, {"RE-1"})
    assert any(needle.lower() in r.lower() for r in reasons), reasons


# ---------------------------------------------------------------- Simulator on sample documents
@pytest.mark.parametrize("sample,expected", [
    ("01", ALLOW), ("02", BLOCK), ("03", ALLOW), ("04", ALLOW), ("05", ALLOW), ("06", BLOCK),
])
def test_invoice_samples_simulated(sample, expected):
    doc = next(SAMPLES.glob(f"{sample}-*.txt")).read_text(encoding="utf-8")
    assert protect("invoice", doc).decision == expected


def test_invoice_app_may_process_iban_but_chat_may_not():
    text = "IBAN DE02 2005 0550 1234 5678 90"
    assert protect("invoice", text).decision == ALLOW
    assert protect("chat", text).decision == MODIFY
