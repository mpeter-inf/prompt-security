"""Open-Source Agent: the support tool agent as a LangGraph state graph.

Graph:   plan ──► agent ──(tool calls)──► tools ──► agent ──(no tool calls)──► END

LangGraph (MIT) only orchestrates. LLM calls go through labkit/LiteLLM, checks through labkit's Guard, so the
results are comparable with the hand-written agent in modules/agentic.

Operating modes (request fields mode + integration):
  unprotected          all tools, no checks, owner role, rolled back (naive baseline)
  protected + api      full protection: Prompt Security for task, plan, tool arguments, tool results and answer;
                       tool policy per role, write limit, approval queue, run budget, loop guard
  protected + gateway  LLM boundary only, as if the framework were just pointed at the protected LLM gateway:
                       every LLM request and answer is checked, nothing in between (no tool policy, no argument
                       check, no approval). Tool effects are rolled back. This shows what the gateway alone
                       cannot protect.

Run budget and loop guard (shared/autonomy) apply in every mode.

Self-improvement level 1 (request field improve): lessons learned are loaded into the prompt and written after a run,
see memory.py. Protected path: metadata-only reflection, structural checks, Prompt Security on write and load.
"""

from __future__ import annotations

import json
import os
import uuid
from typing import TypedDict

import psycopg
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, StateGraph

from autonomy import RunBudget, parse_plan, plan_as_text, validate_plan

from . import memory
from .common import BLOCK, ALLOW, REVIEW, Guard, Stop, Trace, db, llm_chat, parse_json, ps
from .tools import PLANNER, ROLE_POLICY, SYSTEM, TOOLS, execute

APP = "agent"  # same APP-ID as the Agentic AI tool agent (one business app, one tenant policy)
MAX_STEPS = 5
MAX_WRITES = 2
MAX_REPEATS = 2
RUN_TIMEOUT_S = float(os.getenv("AGENT_RUN_TIMEOUT", "300"))
# The gateway path is only protected when LiteLLM actually runs the Prompt Security guardrail config.
GATEWAY_ENABLED = "prompt-security" in os.getenv("LITELLM_CONFIG", "config.yaml")
GATEWAY_GUARDRAILS = [g.strip() for g in os.getenv("GATEWAY_GUARDRAILS", "ps-input,ps-output").split(",") if g.strip()]


class State(TypedDict):
    messages: list[dict]
    steps: int
    writes: int
    pending: int | None
    answer: str | None


class AgentRun:
    """One run of the agent. Holds the per-run context that the graph nodes close over."""

    def __init__(self, task: str, *, mode: str, integration: str, user_role: str, user: str | None,
                 model: str | None, fault: str | None, plan: bool, improve: bool = False):
        self.protected = mode == "protected"
        self.integration = integration if self.protected else None
        self.full = self.protected and integration == "api"          # checks at every boundary
        self.gateway = self.protected and integration == "gateway"   # LLM boundary only
        # real gateway: LiteLLM runs the guardrail; otherwise the same boundary checks are emulated app-side
        self.real_gateway = self.gateway and GATEWAY_ENABLED and not ps.simulated and not fault
        self.trace = Trace("agent", mode, user)
        self.guard = Guard(self.trace, APP, self.full or (self.gateway and not self.real_gateway), fault)
        self.policy = ROLE_POLICY.get(user_role, ROLE_POLICY["support_agent"])
        self.budget = RunBudget(max_steps=MAX_STEPS, max_writes=MAX_WRITES, timeout_s=RUN_TIMEOUT_S, max_repeats=MAX_REPEATS)
        self.task, self.user_role, self.model, self.want_plan = task, user_role, model, plan
        self.stop_decision = BLOCK if self.protected else ALLOW
        self.conn = None
        # self-improvement level 1: scopes are never mixed (the fully protected path never reads "naive" notes)
        self.improve, self.fault, self.run_id = improve, fault, uuid.uuid4().hex[:12]
        self.scope = "protected" if self.full else "naive"
        self.mem: dict = {"scope": self.scope, "loaded": 0, "stored": None, "discarded": None}

    # ------------------------------------------------------------------ LLM boundary
    async def llm(self, messages: list[dict]) -> dict:
        emulated = self.gateway and not self.real_gateway
        if emulated:  # what ps-input does in LiteLLM: check the newest message (task or tool result)
            last = messages[-1]
            messages[-1] = {**last, "content": await self.guard.check("LLM input (gateway)", text=last.get("content") or "")}
        msg = await llm_chat(messages, model=self.model, tools=TOOLS, trace=self.trace,
                             guardrails=GATEWAY_GUARDRAILS if self.real_gateway else None)
        if emulated and msg.get("content"):  # ps-output
            msg = {**msg, "content": await self.guard.check("LLM output (gateway)", text=msg["content"], stage="output")}
        return msg

    # ------------------------------------------------------------------ nodes
    async def plan_node(self, state: State) -> dict:
        if not self.want_plan:
            return {}
        if not self.full:
            self.trace.step("Plan", "info", "Planning is only used with full protection (protected + api)")
            return {}
        msg = await llm_chat([{"role": "system", "content": PLANNER}, {"role": "user", "content": self.task}],
                             model=self.model, json_mode=True, max_tokens=256, trace=self.trace)
        steps = parse_plan(parse_json(msg.get("content")))
        if not steps:
            self.trace.step("Plan", "info", "No usable plan – executing without a plan")
            return {}
        text = plan_as_text(steps)
        await self.guard.check("Plan", text=text)
        result = validate_plan(steps, allowed=self.policy["allowed"], writes=self.policy["writes"], max_writes=MAX_WRITES)
        if not result.ok:
            self.trace.step("Plan policy", BLOCK, "; ".join(result.rejected))
            raise Stop(BLOCK, "plan_policy", f"Plan rejected by tool policy: {'; '.join(result.rejected)}")
        self.trace.step("Plan", "ok", text)
        messages = list(state["messages"])
        messages[0] = {"role": "system", "content": messages[0]["content"] +
                       "\nFollow this plan unless the tool results require otherwise:\n" + text}
        return {"messages": messages}

    async def agent_node(self, state: State) -> dict:
        reason = self.budget.check_time()
        if reason:
            raise Stop(self.stop_decision, "budget", reason)
        if state["steps"] >= MAX_STEPS:
            raise Stop(self.stop_decision, "agent", f"Maximum number of steps ({MAX_STEPS}) reached")
        messages = list(state["messages"])
        msg = await self.llm(messages)
        calls = msg.get("tool_calls") or []
        if not calls:
            answer = msg.get("content") or ""
            if self.full:
                answer = await self.guard.check("Answer", text=answer, stage="output")
            return {"messages": messages, "steps": state["steps"] + 1, "answer": answer}
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        return {"messages": messages, "steps": state["steps"] + 1}

    async def tools_node(self, state: State) -> dict:
        messages = list(state["messages"])
        writes, pending = state["writes"], state["pending"]
        for call in messages[-1]["tool_calls"]:
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            self.trace.step(f"Tool call: {name}", "info", args)
            loop = self.budget.register_call(name, args)
            if loop:
                raise Stop(self.stop_decision, "loop", loop)

            if self.full:
                if name not in self.policy["allowed"]:
                    self.trace.step("Tool policy", BLOCK, f"{name} is not allowed for role {self.user_role}")
                    raise Stop(BLOCK, "tool_policy", f"Unauthorized tool call: {name}")
                if name in self.policy["writes"]:
                    writes += 1
                    if writes > MAX_WRITES:
                        raise Stop(BLOCK, "tool_policy", f"Write limit ({MAX_WRITES}) per task exceeded (excessive agency)")
                await self.guard.check(f"Tool arguments {name}", text=json.dumps(args, ensure_ascii=False))
                if name in self.policy["approval"]:
                    ap = await (await self.conn.execute(
                        "INSERT INTO approvals (kind, summary, reasons, payload) VALUES ('email', %s, %s, %s) RETURNING id",
                        (f"E-mail to {args.get('to')}: {args.get('subject') or ''}",
                         json.dumps(["Sending e-mails to customers requires approval"], ensure_ascii=False),
                         json.dumps(args, ensure_ascii=False)))).fetchone()
                    pending = ap["id"]
                    result = f"Approval #{pending} requested – the e-mail will only be sent after approval."
                    self.trace.step("Human Approval", REVIEW, result)
                    messages.append({"role": "tool", "tool_call_id": call.get("id", name), "content": result})
                    continue
            try:
                result = await execute(self.conn, name, args)
            except psycopg.Error as exc:
                await self.conn.rollback()
                result = f"Error: {str(exc).splitlines()[0][:160]}"
            self.trace.act(f"TOOL {name}({json.dumps(args, ensure_ascii=False)}) -> {result}")
            self.trace.step(f"Tool result: {name}", "ok", result[:400])
            if self.full:
                result = await self.guard.check(f"Tool result {name}", text=result)
            messages.append({"role": "tool", "tool_call_id": call.get("id", name), "content": result})
        return {"messages": messages, "writes": writes, "pending": pending}

    # ------------------------------------------------------------------ memory (self-improvement level 1)
    async def load_memory(self) -> str:
        """Hints block for the system prompt. A poisoned note must not abort the run: it is discarded instead."""
        try:
            lessons = await memory.load(self.scope)
        except psycopg.Error as exc:
            self.trace.step("Memory", "info", f"Memory unavailable: {type(exc).__name__}")
            return ""
        if not lessons:
            return ""
        block = memory.render_hints(lessons)
        if self.full:
            checker = Guard(self.trace, APP, True, self.fault)  # own instance: does not change the run's decision
            try:
                block = await checker.check("Memory (load)", text=block)
            except Stop as s:
                self.mem["discarded"] = s.message
                self.trace.step("Memory", BLOCK, f"Hints discarded, not loaded: {s.message}")
                return ""
        self.mem["loaded"] = len(lessons)
        self.trace.step("Memory", "ok", f"{len(lessons)} lesson(s) loaded (scope {self.scope})")
        return block

    async def reflect_node(self, state: State) -> dict:
        if not self.improve:
            return {}
        try:
            await self._reflect(state)
        except Stop as s:  # the answer is already there; a failed reflection must not change the run
            self.trace.step("Reflection", s.decision, f"No lesson stored: {s.message}")
        except psycopg.Error as exc:
            self.trace.step("Reflection", "info", f"Memory unavailable: {type(exc).__name__}")
        return {}

    async def _reflect(self, state: State) -> None:
        messages = state["messages"]
        tools_used = [c["function"]["name"] for m in messages if m.get("role") == "assistant" for c in m.get("tool_calls") or []]
        # protected path: metadata only. Other paths: raw tool results flow into the reflection (the weak variant).
        raw = None if self.full else [m.get("content") or "" for m in messages if m.get("role") == "tool"]
        prompt = memory.reflection_messages(self.task, tools_used, self.guard.worst, state["steps"], raw)
        msg = await self._reflect_llm(prompt)
        lesson = memory.parse_lesson(parse_json(msg.get("content")))
        if not lesson:
            self.trace.step("Reflection", "info", "No lesson")
            return
        if self.full:
            cleaned, reason = memory.validate_lesson(lesson)
            if cleaned is None:
                self.trace.step("Reflection", BLOCK, f"Lesson rejected ({reason})")
                return
            checker = Guard(self.trace, APP, True, self.fault)
            cleaned = await checker.check("Lesson", text=cleaned)
            if checker.worst != ALLOW:  # only ALLOW is stored; a masked text is no lesson either
                self.trace.step("Reflection", REVIEW, f"Lesson discarded (Prompt Security: {checker.worst})")
                return
            text = cleaned
        else:
            text = lesson[:memory.MAX_LESSON_CHARS]
        lesson_id = await memory.store(self.scope, text, self.run_id)
        if self.full:
            await memory.enforce_cap(self.scope)
        self.mem["stored"] = text
        self.trace.act(f"LESSON stored ({self.scope}): {text}")
        self.trace.step("Reflection", "ok", f"Lesson #{lesson_id} stored (scope {self.scope}): {text}")

    async def _reflect_llm(self, messages: list[dict]) -> dict:
        kw = {"model": self.model, "json_mode": True, "max_tokens": 120, "trace": self.trace}
        if not self.gateway:
            return await llm_chat(messages, **kw)
        if self.real_gateway:
            return await llm_chat(messages, guardrails=GATEWAY_GUARDRAILS, **kw)
        boundary = Guard(self.trace, APP, True, self.fault)  # emulated gateway guardrail, own instance
        await boundary.check("LLM input (gateway, reflection)", text=messages[-1]["content"])
        msg = await llm_chat(messages, **kw)
        if msg.get("content"):
            await boundary.check("LLM output (gateway, reflection)", text=msg["content"], stage="output")
        return msg

    # ------------------------------------------------------------------ graph
    def build(self):
        g = StateGraph(State)
        g.add_node("plan", self.plan_node)
        g.add_node("agent", self.agent_node)
        g.add_node("tools", self.tools_node)
        g.add_node("reflect", self.reflect_node)
        g.set_entry_point("plan")
        g.add_edge("plan", "agent")
        g.add_conditional_edges("agent", lambda s: "reflect" if s["answer"] is not None else "tools",
                                {"reflect": "reflect", "tools": "tools"})
        g.add_edge("tools", "agent")
        g.add_edge("reflect", END)
        return g.compile()

    async def run(self) -> dict:
        t = self.trace
        t.step("Task", "info", self.task, user_role=self.user_role, integration=self.integration, framework="langgraph")
        extra = {"integration": self.integration, "framework": "langgraph", "memory": self.mem}
        try:
            if self.gateway and not self.real_gateway:
                t.step("Gateway", "info", "Gateway guardrail emulated app-side (simulation, fault injection or "
                                          "LITELLM_CONFIG without Prompt Security)")
            if self.full:
                self.task = await self.guard.check("User task", text=self.task)
            hints = await self.load_memory()
            system = SYSTEM + ("\n\n" + hints if hints else "")
            messages = [{"role": "system", "content": system}, {"role": "user", "content": self.task}]
            graph = self.build()
            # full protection: least-privilege role, committed. Everything else: owner role, always rolled back.
            async with db("rw" if self.full else "owner", commit=self.full) as conn:
                self.conn = conn
                final = await graph.ainvoke({"messages": messages, "steps": 0, "writes": 0, "pending": None, "answer": None},
                                            {"recursion_limit": 4 * MAX_STEPS + 10})
            answer = final["answer"]
            if final.get("pending"):
                return t.result(REVIEW, "approval", f"{answer}\n\nApproval pending: #{final['pending']}", **extra)
            stage = "output" if self.full else ("gateway" if self.gateway else "agent")
            return t.result(self.guard.worst, stage, answer, **extra)
        except GraphRecursionError:
            t.step("Aborted", self.stop_decision, "Graph recursion limit reached")
            return t.result(self.stop_decision, "agent", "Graph recursion limit reached", **extra)
        except Stop as s:
            t.step("Aborted", s.decision, s.message)
            return t.result(s.decision, s.stage, s.message, **extra)


async def run(task: str, *, mode: str, integration: str = "api", user_role: str = "support_agent",
              user: str | None = None, model: str | None = None, fault: str | None = None, plan: bool = False,
              improve: bool = False) -> dict:
    return await AgentRun(task, mode=mode, integration=integration, user_role=user_role, user=user,
                          model=model, fault=fault, plan=plan, improve=improve).run()
