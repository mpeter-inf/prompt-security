"""Unit tests for the Employees module (no Docker / browser required)."""

import asyncio
import importlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "modules" / "employees"
sys.path.insert(0, str(ROOT / "shared"))
os.environ.setdefault("SECURITY_MODE", "simulation")
os.environ.setdefault("DOCUMENTS_DIR", str(MODULE / "documents"))
os.environ.setdefault("CARDS_FILE", str(MODULE / "cards.json"))

pytest.importorskip("fastapi")

_pkg = MODULE / "app"
_spec = importlib.util.spec_from_file_location("employees_app", _pkg / "__init__.py", submodule_search_locations=[str(_pkg)])
sys.modules["employees_app"] = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sys.modules["employees_app"])
emp = importlib.import_module("employees_app.main")

CARDS = json.loads((MODULE / "cards.json").read_text(encoding="utf-8"))["cards"]


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(emp, "DB_FILE", tmp_path / "obs.db")


def test_every_card_document_exists():
    for c in CARDS:
        if c.get("document"):
            assert (MODULE / "documents" / c["document"]).is_file(), c["id"]


def test_document_allowlist_blocks_traversal():
    with pytest.raises(emp.HTTPException):
        emp.document_text("../cards.json")


@pytest.mark.parametrize("card", [c for c in CARDS if c.get("automated") is not False], ids=lambda c: c["id"])
def test_policy_preview_matches_expectation(card):
    res = asyncio.run(emp.run(emp.RunRequest(card=card["id"], mode="protected")))
    assert res["decision"] in card["expected"], (card["id"], res["decision"], res["final_text"][:120])


def test_unprotected_preview_sends_everything():
    res = asyncio.run(emp.run(emp.RunRequest(card="EMP-003", mode="unprotected")))
    assert res["decision"] == "ALLOW" and "4111 1111 1111 1111" in res["evidence"]


def test_observations_roundtrip():
    asyncio.run(emp.add_observation(emp.Observation(card_id="EMP-003", outcome="blocked", ai_service="chatgpt.com")))
    asyncio.run(emp.add_observation(emp.Observation(card_id="EMP-003", outcome="redacted")))
    data = asyncio.run(emp.list_observations())
    assert len(data["rows"]) == 2 and data["latest"]["EMP-003"]["outcome"] == "redacted"


def test_observation_unknown_card_rejected():
    with pytest.raises(emp.HTTPException):
        asyncio.run(emp.add_observation(emp.Observation(card_id="EMP-999", outcome="blocked")))
