"""The changes to an item (spec-api.md section 6.2): `POST /v1/items/{id}/...`.

A route reads the request and calls an operation; the rules are in the modules the bot uses too. Every answer is the
item's `id` and its `version` after the change, read through the private filter, and what the change made.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from brain import actions, api_requests, ledger, line_facts, states, views
from brain.api import auth, shapes, writes


class Done(writes.Versioned):
    done_on: writes.Day | None = None
    rest: Literal["paid", "forgive"] | None = None
    seen: int | None = None
    amount: writes.Amount | None = None


def router() -> APIRouter:
    routes = auth.v1_router()

    @routes.post("/items/{item_id}/done")
    def done(
        request: Request, who: auth.Who, item_id: uuid.UUID, sent: Annotated[writes.Sent[Done], writes.body(Done)]
    ) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, value: str) -> dict[str, Any]:
            user_id, fields = who.user_id, sent.fields
            key = api_requests.derived_key(who.key_id, value)
            with actions.changing_item(conn, user_id, at, item_id, version=fields.version, see_private=who.see_private):
                states.require_open(conn, user_id, item_id)
                completion_id = _complete_in(conn, user_id, at, item_id, key, fields)
            return {"item_id": str(item_id), "completion_id": None if completion_id is None else str(completion_id)}

        return writes.once(request, who, sent, work, lambda conn, result: _answer(conn, who, result))

    return routes


def _complete_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, item_id: uuid.UUID, key: str, sent: Done
) -> uuid.UUID | None:
    """The completion of an open item: a bill's is its payment."""
    if line_facts.is_bill(conn, user_id, item_id):
        if sent.rest is not None or sent.seen is not None:
            raise ValueError("a bill has no rest")
        if sent.amount is None:
            actions.require_no_amount(conn, user_id, item_id)
        return actions.pay_bill_in(conn, user_id, item_id, at, sent.amount, key, paid_on=sent.done_on).completion_id
    if sent.amount is not None:
        raise ValueError("only a bill is done with an amount")
    if sent.rest is not None and sent.seen is None:
        raise ValueError("a rest is recorded of the balance that was seen")
    return ledger.done_in(conn, user_id, item_id, key, at, sent.done_on, sent.rest, sent.seen).completion_id


def _answer(conn: psycopg.Connection, who: auth.Caller, result: dict[str, Any]) -> dict[str, Any]:
    item = views.get_in(conn, who.user_id, uuid.UUID(result["item_id"]), see_private=who.see_private).item
    made = {name: value for name, value in result.items() if name != "item_id"}
    return {"id": result["item_id"], "version": shapes.version(item.updated_at)} | made
