"""The changes to an item (spec-api.md section 6.2): `POST /v1/items/{id}/...`.

A route reads the request and calls an operation; the rules are in the modules the bot uses too. Every answer is the
item's `id` and its `version` after the change, read through the private filter, and what the change made.
"""

import uuid
from collections.abc import Callable
from datetime import date, datetime
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from brain import actions, api_requests, follow_up, ledger, line_facts, occurrences, states, views
from brain.api import auth, shapes, writes
from brain.errors import NotFound, NotOpen, Refused


class Drop(writes.Versioned):
    balance: Literal["keep", "forgive"] | None = None
    seen: int | None = None


class UndoDone(writes.Versioned):
    completion_id: uuid.UUID


class Snooze(writes.Versioned):
    choice: str
    day: writes.Day | None = None


class Reschedule(writes.Versioned):
    day: writes.Day


class Done(writes.Versioned):
    done_on: writes.Day | None = None
    rest: Literal["paid", "forgive"] | None = None
    seen: int | None = None
    amount: writes.Amount | None = None


# A change to a locked item, at an instant. What it adds to the answer.
Apply = Callable[[psycopg.Connection, datetime], dict[str, Any]]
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
            if (fields.balance == "forgive") != (fields.seen is not None):
                raise ValueError("a balance that was not seen is not forgiven, and no other choice names one")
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

    def change(request: Request, who: auth.Caller, item_id: uuid.UUID, sent: writes.Sent, apply: Apply) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, _: str) -> dict[str, Any]:
            with actions.changing_item(
                conn, who.user_id, at, item_id, version=sent.fields.version, see_private=who.see_private
            ):
                made = apply(conn, at)
            return {"item_id": str(item_id)} | made

        def render(conn: psycopg.Connection, result: dict[str, Any]) -> dict[str, Any]:
            made = {name: value for name, value in result.items() if name != "item_id"}
            return _versioned(_item(conn, who, result)) | made

        return writes.once(request, who, sent, work, render)

    def undo(
        request: Request, who: auth.Caller, item_id: uuid.UUID, sent: writes.Sent, reverse: Reverse
    ) -> JSONResponse:
        return change(request, who, item_id, sent, lambda conn, at: {"changed": reverse(conn, at)})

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

    @routes.post("/items/{item_id}/snooze")
    def snooze(
        request: Request, who: auth.Who, item_id: uuid.UUID, sent: Annotated[writes.Sent[Snooze], writes.body(Snooze)]
    ) -> JSONResponse:
        choice, day = sent.fields.choice, sent.fields.day
        # Before the version check: a body out of form is a 422 whatever the item is.
        if choice not in follow_up.SNOOZE_CHOICES:
            raise ValueError("unknown kind of snooze")

        def apply(conn: psycopg.Connection, at: datetime) -> dict[str, Any]:
            return {"ask": _snooze_in(conn, who.user_id, at, item_id, choice, day)}

        return change(request, who, item_id, sent, apply)

    @routes.post("/items/{item_id}/undo-snooze")
    def undo_snooze(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[writes.Versioned], writes.body(writes.Versioned)],
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> dict[str, Any]:
            standing = follow_up.standing_snooze_in(conn, who.user_id, item_id, at)
            if standing is None:
                raise Refused("not_snoozed")
            actions.undo_snooze_in(conn, who.user_id, item_id, at, standing.revision)
            return {}

        return change(request, who, item_id, sent, apply)

    @routes.post("/items/{item_id}/keep")
    def keep(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[writes.Versioned], writes.body(writes.Versioned)],
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> dict[str, Any]:
            states.require_open(conn, who.user_id, item_id)
            follow_up.keep_in(conn, who.user_id, item_id, at)
            return {}

        return change(request, who, item_id, sent, apply)

    @routes.post("/items/{item_id}/reschedule")
    def reschedule(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[Reschedule], writes.body(Reschedule)],
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> dict[str, Any]:
            states.require_open(conn, who.user_id, item_id)
            previous = follow_up.reschedule_in(conn, who.user_id, item_id, at, sent.fields.day)
            return {"previous": None if previous is None else previous.isoformat()}

        return change(request, who, item_id, sent, apply)

    @routes.post("/items/{item_id}/skip-once")
    def skip_once(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[writes.Versioned], writes.body(writes.Versioned)],
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> dict[str, Any]:
            _skip_in(conn, who.user_id, at, item_id)
            return {}

        return change(request, who, item_id, sent, apply)

    @routes.post("/items/{item_id}/swap-turn")
    def swap_turn(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[writes.Versioned], writes.body(writes.Versioned)],
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> dict[str, Any]:
            _swap_turn_in(conn, who.user_id, at, item_id)
            return {}

        return change(request, who, item_id, sent, apply)

    return routes


def _snooze_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    choice: str,
    day: date | None,
) -> bool:
    """Hold back an open item's reminders. Whether to ask now to keep or drop it."""
    states.require_open(conn, user_id, item_id)
    if choice not in follow_up.snooze_choices_in(conn, user_id, at):
        raise Refused("not_offered")
    # The caller checked the version under the item's lock, so no other change can come in between.
    revision = follow_up.revision_in(conn, user_id, item_id)
    return follow_up.snooze_in(conn, user_id, item_id, at, choice, revision, day).ask


def _skip_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, item_id: uuid.UUID) -> None:
    """Skip the occurrence an open repeating item is on, as the version the caller read shows it."""
    states.require_open(conn, user_id, item_id)
    occurrence = occurrences.occurrence_of(conn, user_id, item_id)
    if occurrence is None or not follow_up.skip_once_in(conn, user_id, item_id, at, occurrence.day):
        raise Refused("not_repeating")


def _swap_turn_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, item_id: uuid.UUID) -> None:
    # `follow_up.swap_turn_in` does not look at the state.
    states.require_open(conn, user_id, item_id)
    turns = follow_up.rhythm_in(conn, user_id, item_id).turns
    if turns is None:
        raise Refused("no_turns")
    _, anchor = turns
    follow_up.swap_turn_in(conn, user_id, item_id, at, anchor)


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
    if (sent.rest is None) != (sent.seen is None):
        raise ValueError("a rest is recorded of the balance that was seen, and nothing else names one")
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
