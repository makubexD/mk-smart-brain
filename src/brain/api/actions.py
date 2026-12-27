"""The changes to an item (spec-api.md section 6.2): `POST /v1/items/{id}/...`.

A route reads the request and calls an operation; the rules are in the modules the bot uses too. Every answer is the
item's `id` and its `version` after the change, read through the private filter, and what the change made.
"""

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from brain import actions, api_requests, ledger, line_facts, states, views
from brain.api import auth, shapes, writes
from brain.errors import NotFound, NotOpen


class Drop(writes.Versioned):
    balance: Literal["keep", "forgive"] | None = None
    seen: int | None = None


class UndoDone(writes.Versioned):
    completion_id: uuid.UUID


class Done(writes.Versioned):
    done_on: writes.Day | None = None
    rest: Literal["paid", "forgive"] | None = None
    seen: int | None = None
    amount: writes.Amount | None = None


# Takes the completion or the drop back, at an instant. Whether that changed anything.
Reverse = Callable[[psycopg.Connection, datetime], bool]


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

        def render(conn: psycopg.Connection, result: dict[str, Any]) -> dict[str, Any]:
            return _versioned(_item(conn, who, result)) | {"completion_id": result["completion_id"]}

        return writes.once(request, who, sent, work, render)

    @routes.post("/items/{item_id}/drop")
    def drop(
        request: Request, who: auth.Who, item_id: uuid.UUID, sent: Annotated[writes.Sent[Drop], writes.body(Drop)]
    ) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, value: str) -> dict[str, Any]:
            user_id, fields = who.user_id, sent.fields
            if fields.balance == "forgive" and fields.seen is None:
                raise ValueError("a balance that was not seen is not forgiven")
            key = api_requests.derived_key(who.key_id, value)
            with actions.changing_item(
                conn, user_id, at, item_id, waits=True, version=fields.version, see_private=who.see_private
            ):
                dropped = ledger.drop_in(
                    conn, user_id, item_id, key, at, fields.balance, fields.seen, see_private=who.see_private
                )
                if dropped is None:
                    raise NotOpen(states.state_of(conn, user_id, item_id))
            completion_id = dropped.completion_id
            return {
                "item_id": str(item_id),
                "completion_id": None if completion_id is None else str(completion_id),
                "released": [str(each) for each in dropped.released],
            }

        def render(conn: psycopg.Connection, result: dict[str, Any]) -> dict[str, Any]:
            item = _item(conn, who, result)
            completion = {} if result["completion_id"] is None else {"completion_id": result["completion_id"]}
            released = [each for each in result["released"] if _is_shown(conn, who, uuid.UUID(each))]
            return _versioned(item) | {"state": item.state, "released": released} | completion

        return writes.once(request, who, sent, work, render)

    def undo(
        request: Request, who: auth.Caller, item_id: uuid.UUID, sent: writes.Sent, reverse: Reverse
    ) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, _: str) -> dict[str, Any]:
            with actions.changing_item(
                conn, who.user_id, at, item_id, version=sent.fields.version, see_private=who.see_private
            ):
                changed = reverse(conn, at)
            return {"item_id": str(item_id), "changed": changed}

        def render(conn: psycopg.Connection, result: dict[str, Any]) -> dict[str, Any]:
            return _versioned(_item(conn, who, result)) | {"changed": result["changed"]}

        return writes.once(request, who, sent, work, render)

    @routes.post("/items/{item_id}/undo-done")
    def undo_done(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[UndoDone], writes.body(UndoDone)],
    ) -> JSONResponse:
        def reverse(conn: psycopg.Connection, at: datetime) -> bool:
            return ledger.undo_done_in(conn, who.user_id, item_id, sent.fields.completion_id, at)

        return undo(request, who, item_id, sent, reverse)

    @routes.post("/items/{item_id}/undo-drop")
    def undo_drop(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[writes.Versioned], writes.body(writes.Versioned)],
    ) -> JSONResponse:
        def reverse(conn: psycopg.Connection, at: datetime) -> bool:
            return ledger.undo_drop_in(conn, who.user_id, item_id, at)

        return undo(request, who, item_id, sent, reverse)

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


def _item(conn: psycopg.Connection, who: auth.Caller, result: dict[str, Any]) -> views.Item:
    """The changed item as it is now. `NotFound` if the key can no longer see it."""
    return views.get_in(conn, who.user_id, uuid.UUID(result["item_id"]), see_private=who.see_private).item


def _versioned(item: views.Item) -> dict[str, Any]:
    return {"id": str(item.id), "version": shapes.version(item.updated_at)}


def _is_shown(conn: psycopg.Connection, who: auth.Caller, item_id: uuid.UUID) -> bool:
    try:
        states.require_visible_in(conn, who.user_id, item_id, who.see_private)
    except NotFound:
        return False
    return True
