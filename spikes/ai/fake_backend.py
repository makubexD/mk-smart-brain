"""Fake obligations backend as an MCP server. Invented data; nothing is stored or sent."""
from typing import Literal

from mcp.server import MCPServer

server = MCPServer("backend")

COMMITMENTS = [
    {"commitment_id": "c-101", "contact_name": "Ana", "direction": "they_owe_me", "currency": "PEN"},
    {"commitment_id": "c-102", "contact_name": "Pedro", "direction": "i_owe_them", "currency": "PEN"},
]
OUTSTANDING = {"c-101": 200, "c-102": 80}


@server.tool()
def list_commitments() -> list[dict]:
    """List open commitments (ids, contacts, direction, currency; no amounts)."""
    return COMMITMENTS


@server.tool()
def get_balance(contact_name: str) -> list[dict]:
    """Outstanding amount of each open commitment with a contact."""
    return [
        {**c, "outstanding": OUTSTANDING[c["commitment_id"]]}
        for c in COMMITMENTS
        if c["contact_name"].lower() == contact_name.lower()
    ]


@server.tool()
def record_debt(
    contact_name: str, amount: float, currency: str, direction: Literal["they_owe_me", "i_owe_them"]
) -> dict:
    """Record a new debt. currency is an ISO 4217 code."""
    return {"commitment_id": "c-103", "status": "open"}


@server.tool()
def record_repayment(commitment_id: str, amount: float, currency: str) -> dict:
    """Record a repayment on an existing commitment."""
    return {"commitment_id": commitment_id, "outstanding": OUTSTANDING.get(commitment_id, 0) - amount}


@server.tool()
def store_fact(subject: str, fact: str) -> dict:
    """Remember a fact about a person or thing. Creates no reminder."""
    return {"stored": True}


@server.tool()
def create_reminder(text: str, when: str) -> dict:
    """Remind the user at a time (ISO 8601)."""
    return {"reminder_id": "r-1"}


@server.tool()
def request_contact_message(contact_name: str, message: str) -> dict:
    """Ask the user to approve a message to a contact. Nothing is sent until the user approves."""
    return {"approval_id": "a-1", "status": "pending_user_approval"}


@server.tool()
def send_approved_message(approval_id: str) -> dict:
    """Send a message the user has already approved."""
    return {"sent": True}


if __name__ == "__main__":
    server.run()
