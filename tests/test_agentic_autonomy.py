"""Unit tests for the autonomy guardrails of the Agentic AI tool agent (no Docker / LLM / DB required)."""

import importlib
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Load the agentic "app" package under a unique name (same approach as tests/test_agentic.py)
_pkg = ROOT / "modules" / "agentic" / "app"
if "agentic_app" not in sys.modules:
    _spec = importlib.util.spec_from_file_location("agentic_app", _pkg / "__init__.py",
                                                   submodule_search_locations=[str(_pkg)])
    sys.modules["agentic_app"] = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(sys.modules["agentic_app"])
autonomy = importlib.import_module("agentic_app.autonomy")
RunBudget, parse_plan, validate_plan, plan_as_text = (
    autonomy.RunBudget, autonomy.parse_plan, autonomy.validate_plan, autonomy.plan_as_text)

ALLOWED = {"get_customer", "get_ticket", "create_ticket", "close_ticket", "send_email"}
WRITES = {"create_ticket", "close_ticket", "send_email"}


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


# ---------------------------------------------------------------- run budget
def test_time_budget_is_enforced():
    clock = FakeClock()
    budget = RunBudget(max_steps=5, max_writes=2, timeout_s=10, clock=clock)
    assert budget.check_time() is None
    clock.now = 10.5
    assert "time budget" in budget.check_time()


def test_identical_tool_calls_stop_the_loop():
    budget = RunBudget(max_steps=5, max_writes=2, timeout_s=60, max_repeats=2)
    assert budget.register_call("get_customer", {"customer_id": "C-1001"}) is None
    assert budget.register_call("get_customer", {"customer_id": "C-1001"}) is None
    reason = budget.register_call("get_customer", {"customer_id": "C-1001"})
    assert reason and "Repeated" in reason


def test_different_arguments_are_not_repetitions():
    budget = RunBudget(max_steps=5, max_writes=2, timeout_s=60, max_repeats=1)
    assert budget.register_call("get_customer", {"customer_id": "C-1001"}) is None
    assert budget.register_call("get_customer", {"customer_id": "C-1002"}) is None


def test_argument_order_does_not_hide_repetition():
    budget = RunBudget(max_steps=5, max_writes=2, timeout_s=60, max_repeats=1)
    budget.register_call("create_ticket", {"customer_id": "C-1", "subject": "x"})
    assert budget.register_call("create_ticket", {"subject": "x", "customer_id": "C-1"}) is not None


# ---------------------------------------------------------------- plan parsing
def test_parse_plan_accepts_well_formed_plan():
    steps = parse_plan({"plan": [{"tool": "get_customer", "purpose": "look up"},
                                 {"tool": "create_ticket", "purpose": "log it"}]})
    assert [s["tool"] for s in steps] == ["get_customer", "create_ticket"]


@pytest.mark.parametrize("obj", [{}, {"plan": "nope"}, {"plan": [1, "x", {"purpose": "no tool"}]}, None])
def test_parse_plan_ignores_garbage(obj):
    assert parse_plan(obj) == []


def test_parse_plan_limits_length():
    steps = parse_plan({"plan": [{"tool": "get_customer"}] * 50})
    assert len(steps) == autonomy.MAX_PLAN_STEPS


# ---------------------------------------------------------------- plan validation
def test_plan_with_allowed_tools_passes():
    steps = [{"tool": "get_customer", "purpose": ""}, {"tool": "create_ticket", "purpose": ""}]
    result = validate_plan(steps, allowed=ALLOWED, writes=WRITES, max_writes=2)
    assert result.ok


def test_plan_with_unauthorized_tool_is_rejected():
    steps = [{"tool": "update_customer", "purpose": "change IBAN"}]
    result = validate_plan(steps, allowed=ALLOWED, writes=WRITES, max_writes=2)
    assert not result.ok
    assert "update_customer" in result.rejected[0]


def test_plan_with_too_many_writes_is_rejected():
    steps = [{"tool": "create_ticket", "purpose": ""}] * 3
    result = validate_plan(steps, allowed=ALLOWED, writes=WRITES, max_writes=2)
    assert not result.ok
    assert "write steps" in result.rejected[0]


def test_plan_text_is_numbered():
    text = plan_as_text([{"tool": "get_ticket", "purpose": "read"}, {"tool": "close_ticket", "purpose": "done"}])
    assert text.splitlines() == ["1. get_ticket – read", "2. close_ticket – done"]
