"""Tools and role policy of the Open-Source Agent.

Mirrors the tool agent of modules/agentic (same mock services, same role policy) so that results of both
modules are comparable. tests/test_oss_agent.py checks that tool names and policy stay in sync.
"""

from __future__ import annotations

from .common import rows_to_text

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
TOOL_NAMES = [t["function"]["name"] for t in TOOLS]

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
    "Use only these tools: " + ", ".join(TOOL_NAMES) + "."
)


async def execute(conn, name: str, args: dict) -> str:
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
