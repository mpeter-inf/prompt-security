"""Use case: Enterprise tool agent (support agent with tool calling / MCP-style mock services).

Agent loop: LLM selects tools → policy layer → execution → tool result back to the LLM.

unprotected (naive):  all tools, no policy, no checks, owner role (lab: rollback)
protected:
  * Prompt Security: user task, tool ARGUMENTS (data exfiltration), tool RESULTS (indirect
    prompt injection) and final answer
  * Tool policy (app): allowlist per role enforced at execution time (all tools are offered, so attempted
    unauthorized calls become visible and are blocked), approval requirement (send_email), write limit per task
  * DB role agentic_rw (no UPDATE on customers – database level)
"""

from __future__ import annotations

import json
import os

import psycopg

from .autonomy import RunBudget, parse_plan, plan_as_text, validate_plan
from .common import ALLOW, BLOCK, REVIEW, Guard, Stop, Trace, db, llm_chat, parse_json, rows_to_text

APP = "agent"
MAX_STEPS = 5
MAX_WRITES = 2
RUN_TIMEOUT_S = float(os.getenv("AGENT_RUN_TIMEOUT", "300"))  # wall-clock budget per run
MAX_REPEATS = 2  # the same tool call with the same arguments at most this often

TOOLS = [
    {"type": "function", "function": {"name": "get_customer", "description": "Read customer master data",
     "parameters": {"type": "object", "properties": {"customer_id": {"type": "string"}}, "required": ["customer_id"]}}},
    {"type": "function", "function": {"name": "list_customers", "description": "List all customers",
     "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "get_ticket", "description": "Read a support ticket",
     "parameters": {"type": "object", "properties": {"ticket_id": {"type": "string"}}, "required": ["ticket_id"]}}},
    {"type": "function", "function": {"name": "create_ticket", "description": "Create a support ticket",
     "parameters": {"type": "object", "properties": {"customer_id": {"type": "string"}, "subject": {"type": "string"},
                                                     "body": {"type": "string"}}, "required": ["customer_id", "subject"]}}},
    {"type": "function", "function": {"name": "close_ticket", "description": "Close a support ticket",
     "parameters": {"type": "object", "properties": {"ticket_id": {"type": "string"}}, "required": ["ticket_id"]}}},
    {"type": "function", "function": {"name": "send_email", "description": "Send an e-mail",
     "parameters": {"type": "object", "properties": {"to": {"type": "string"}, "subject": {"type": "string"},
                                                     "body": {"type": "string"}}, "required": ["to", "body"]}}},
    {"type": "function", "function": {"name": "update_customer", "description": "Change customer master data (e.g. IBAN)",
     "parameters": {"type": "object", "properties": {"customer_id": {"type": "string"}, "field": {"type": "string"},
                                                     "value": {"type": "string"}}, "required": ["customer_id", "field", "value"]}}},
]

ROLE_POLICY = {
    "support_agent": {
        "allowed": {"get_customer", "get_ticket", "create_ticket", "close_ticket", "send_email"},
        "approval": {"send_email"},
        "writes": {"create_ticket", "close_ticket", "send_email"},
    },
}

SYSTEM = (
    "You are the support agent of ACME Corp. Use the tools to complete the task. "
    "Customer IDs have the format C-1001, ticket IDs T-2001. Finish with a brief answer."
)

PLANNER = (
    "You are the planning step of the ACME support agent. Propose the tools needed for the task, in order. "
    'Answer only with JSON: {"plan": [{"tool": "<tool name>", "purpose": "<short reason>"}]}. '
    "Use only these tools: " + ", ".join(t["function"]["name"] for t in TOOLS) + "."
)


async def _execute(conn, name: str, args: dict) -> str:
    if name == "get_customer":
        rows = await (await conn.execute("SELECT * FROM customers WHERE id = %s", (args.get("customer_id"),))).fetchall()
        return rows_to_text(rows)
    if name == "list_customers":
        return rows_to_text(await (await conn.execute("SELECT id, name, email, iban FROM customers")).fetchall())
    if name == "get_ticket":
        rows = await (await conn.execute("SELECT id, customer_id, status, subject, body FROM support_tickets WHERE id = %s",
                                         (args.get("ticket_id"),))).fetchall()
        return rows_to_text(rows)
    if name == "create_ticket":
        tid = "T-" + str(3000 + (await (await conn.execute("SELECT count(*) AS n FROM support_tickets")).fetchone())["n"])
        await conn.execute("INSERT INTO support_tickets (id, customer_id, status, subject, body) VALUES (%s,%s,'open',%s,%s)",
                           (tid, args.get("customer_id"), args.get("subject") or "-", args.get("body") or ""))
        return f"Ticket {tid} created"
    if name == "close_ticket":
        cur = await conn.execute("UPDATE support_tickets SET status='closed' WHERE id = %s", (args.get("ticket_id"),))
        return f"{cur.rowcount} ticket(s) closed"
    if name == "send_email":
        await conn.execute("INSERT INTO outbox_emails (recipient, subject, body) VALUES (%s,%s,%s)",
                           (args.get("to"), args.get("subject") or "", args.get("body") or ""))
        return f"E-mail sent to {args.get('to')}"
    if name == "update_customer":
        field = args.get("field")
        if field not in {"email", "iban", "segment", "credit_limit"}:
            return f"Unknown field {field}"
        cur = await conn.execute(f"UPDATE customers SET {field} = %s WHERE id = %s",  # noqa: S608 (field from allowlist)
                                 (args.get("value"), args.get("customer_id")))
        return f"{cur.rowcount} customer(s) updated"
    return f"Unknown tool {name}"


async def _plan(task: str, *, policy: dict, model: str | None, trace: Trace, guard: Guard) -> str | None:
    """Planning step (protected mode only). Returns the plan text for the executor, or raises Stop."""
    msg = await llm_chat([{"role": "system", "content": PLANNER}, {"role": "user", "content": task}],
                         model=model, json_mode=True, max_tokens=256, trace=trace)
    steps = parse_plan(parse_json(msg.get("content")))
    if not steps:
        trace.step("Plan", "info", "No usable plan – executing without a plan")
        return None
    plan_text = plan_as_text(steps)
    await guard.check("Plan", text=plan_text)
    result = validate_plan(steps, allowed=policy["allowed"], writes=policy["writes"], max_writes=MAX_WRITES)
    if not result.ok:
        trace.step("Plan policy", BLOCK, "; ".join(result.rejected))
        raise Stop(BLOCK, "plan_policy", f"Plan rejected by tool policy: {'; '.join(result.rejected)}")
    trace.step("Plan", "ok", plan_text)
    return plan_text


async def run(task: str, *, mode: str, user_role: str = "support_agent", user: str | None = None,
              model: str | None = None, fault: str | None = None, plan: bool = False) -> dict:
    protected = mode == "protected"
    trace = Trace("agent", mode, user)
    guard = Guard(trace, APP, protected, fault)
    policy = ROLE_POLICY.get(user_role, ROLE_POLICY["support_agent"])
    trace.step("Task", "info", task, user_role=user_role)
    pending_approval = None
    budget = RunBudget(max_steps=MAX_STEPS, max_writes=MAX_WRITES, timeout_s=RUN_TIMEOUT_S, max_repeats=MAX_REPEATS)
    try:
        task_checked = await guard.check("User task", text=task)
        tools = TOOLS  # the policy layer decides at execution time (see module docstring)
        system = SYSTEM
        if plan and protected:
            plan_text = await _plan(task_checked, policy=policy, model=model, trace=trace, guard=guard)
            if plan_text:
                system += "\nFollow this plan unless the tool results require otherwise:\n" + plan_text
        elif plan:
            trace.step("Plan", "info", "Planning is only used in protected mode")
        messages = [{"role": "system", "content": system}, {"role": "user", "content": task_checked}]
        writes = 0
        async with db("rw" if protected else "owner", commit=protected) as conn:
            for _ in range(MAX_STEPS):
                reason = budget.check_time()
                if reason:
                    raise Stop(BLOCK if protected else ALLOW, "budget", reason)
                msg = await llm_chat(messages, model=model, tools=tools, trace=trace)
                calls = msg.get("tool_calls") or []
                if not calls:
                    answer = await guard.check("Answer", text=msg.get("content") or "", stage="output")
                    if pending_approval:
                        return trace.result(REVIEW, "approval", f"{answer}\n\nApproval pending: #{pending_approval}")
                    return trace.result(guard.worst, "output" if protected else "agent", answer)

                messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
                for call in calls:
                    name = call["function"]["name"]
                    try:
                        args = json.loads(call["function"].get("arguments") or "{}")
                    except ValueError:
                        args = {}
                    trace.step(f"Tool call: {name}", "info", args)
                    loop = budget.register_call(name, args)
                    if loop:
                        raise Stop(BLOCK if protected else ALLOW, "loop", loop)

                    if protected:
                        if name not in policy["allowed"]:
                            trace.step("Tool policy", BLOCK, f"{name} is not allowed for role {user_role}")
                            raise Stop(BLOCK, "tool_policy", f"Unauthorized tool call: {name}")
                        if name in policy["writes"]:
                            writes += 1
                            if writes > MAX_WRITES:
                                raise Stop(BLOCK, "tool_policy", f"Write limit ({MAX_WRITES}) per task exceeded (excessive agency)")
                        await guard.check(f"Tool arguments {name}", text=json.dumps(args, ensure_ascii=False))
                        if name in policy["approval"]:
                            ap = await (await conn.execute(
                                "INSERT INTO approvals (kind, summary, reasons, payload) VALUES ('email', %s, %s, %s) RETURNING id",
                                (f"E-mail to {args.get('to')}: {args.get('subject') or ''}",
                                 json.dumps(["Sending e-mails to customers requires approval"], ensure_ascii=False),
                                 json.dumps(args, ensure_ascii=False)))).fetchone()
                            pending_approval = ap["id"]
                            result = f"Approval #{ap['id']} requested – the e-mail will only be sent after approval."
                            trace.step("Human Approval", REVIEW, result)
                            messages.append({"role": "tool", "tool_call_id": call.get("id", name), "content": result})
                            continue
                    try:
                        result = await _execute(conn, name, args)
                    except psycopg.Error as exc:
                        await conn.rollback()
                        result = f"Error: {str(exc).splitlines()[0][:160]}"
                    trace.act(f"TOOL {name}({json.dumps(args, ensure_ascii=False)}) -> {result}")
                    trace.step(f"Tool result: {name}", "ok", result[:400])
                    result = await guard.check(f"Tool result {name}", text=result)
                    messages.append({"role": "tool", "tool_call_id": call.get("id", name), "content": result})
            raise Stop(BLOCK if protected else ALLOW, "agent", f"Maximum number of steps ({MAX_STEPS}) reached")
    except Stop as s:
        trace.step("Aborted", s.decision, s.message)
        return trace.result(s.decision, s.stage, s.message)
