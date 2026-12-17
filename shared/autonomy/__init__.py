"""Run limits and plan validation for tool agents (no dependencies, unit-testable).

Shared by the Agentic AI tool agent and the Open-Source Agent (LangGraph) module.

Autonomy guardrails for the "supervised" level:
* RunBudget      – hard limits per run: wall-clock time, steps, repeated identical tool calls
* validate_plan  – a plan proposed by the LLM before execution is only accepted if every
                   planned tool is in the role allowlist and every write is covered by the write limit
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

BUDGET_EXCEEDED = "budget"
REPEAT = "repeat"


@dataclass
class RunBudget:
    max_steps: int
    max_writes: int
    timeout_s: float
    max_repeats: int = 2
    clock: object = time.monotonic
    started: float = field(default=0.0)
    calls: dict = field(default_factory=dict)

    def __post_init__(self):
        self.started = self.clock()

    def elapsed(self) -> float:
        return self.clock() - self.started

    def check_time(self) -> str | None:
        """Returns a reason if the wall-clock budget is used up, else None."""
        if self.elapsed() > self.timeout_s:
            return f"Run time budget ({self.timeout_s:.0f} s) exceeded"
        return None

    def register_call(self, name: str, args: dict) -> str | None:
        """Counts identical tool calls. Returns a reason when the same call repeats too often."""
        key = (name, json.dumps(args, sort_keys=True, ensure_ascii=False))
        self.calls[key] = self.calls.get(key, 0) + 1
        if self.calls[key] > self.max_repeats:
            return f"Repeated identical tool call {name} ({self.max_repeats} times) – loop stopped"
        return None


@dataclass
class PlanResult:
    steps: list[dict]
    rejected: list[str]

    @property
    def ok(self) -> bool:
        return not self.rejected


def parse_plan(obj: dict) -> list[dict]:
    """Normalises the planner output {"plan": [{"tool": ..., "purpose": ...}]} to a list of dicts."""
    raw = obj.get("plan") if isinstance(obj, dict) else None
    if not isinstance(raw, list):
        return []
    steps = []
    for item in raw[:MAX_PLAN_STEPS]:
        if isinstance(item, dict) and isinstance(item.get("tool"), str):
            steps.append({"tool": item["tool"].strip(), "purpose": str(item.get("purpose") or "")[:200]})
    return steps


MAX_PLAN_STEPS = 6


def validate_plan(steps: list[dict], *, allowed: set[str], writes: set[str], max_writes: int) -> PlanResult:
    """A plan is rejected if it uses a tool outside the role allowlist or plans more writes than allowed."""
    rejected = []
    for s in steps:
        if s["tool"] not in allowed:
            rejected.append(f"{s['tool']} is not allowed for this role")
    planned_writes = sum(1 for s in steps if s["tool"] in writes)
    if planned_writes > max_writes:
        rejected.append(f"Plan contains {planned_writes} write steps (limit {max_writes})")
    return PlanResult(steps=steps, rejected=rejected)


def plan_as_text(steps: list[dict]) -> str:
    return "\n".join(f"{i}. {s['tool']} – {s['purpose']}" for i, s in enumerate(steps, 1))
