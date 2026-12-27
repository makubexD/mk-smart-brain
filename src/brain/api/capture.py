"""`POST /v1/capture` and its parts (spec-api.md section 6.2): a text in plain Spanish, as if written to the bot."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import model_validator

from brain import api_requests, capture, capture_store, ledger, states, views
from brain.api import auth, shapes, writes
from brain.errors import NotFound


class Text(writes.Body):
    text: str


class PartAction(writes.Body):
    action: Literal["confirm", "remove"]
    # A currency, a direction, an id, a day of the month, a day of return or a time as `HHMM`.
    choice: str | int | None = None
    above: Literal["rest", "raise"] | None = None
    seen: int | None = None

    @model_validator(mode="after")
    def _removal_takes_no_choice(self) -> PartAction:
        if self.action == "remove" and self.model_fields_set != {"action"}:
            raise ValueError("a removal takes no choice")
        return self


def router() -> APIRouter:
    routes = auth.v1_router()

    @routes.post("/capture")
    def capture_text(
        request: Request, who: auth.Who, sent: Annotated[writes.Sent[Text], writes.body(Text)]
    ) -> JSONResponse:
        at = request.app.state.clock.now()

        def captured(conn: psycopg.Connection) -> capture.Captured | capture.Proposed | capture.Answer:
            """What the text makes. Asked again, it gives what it made and makes nothing."""
            message_id = api_requests.message_id(who.key_id, sent.key)
            return capture.capture_in(
                conn,
                who.user_id,
                at,
                sent.fields.text,
                api_requests.CHANNEL,
                message_id,
                see_private=who.see_private,
            )

        def work(conn: psycopg.Connection, *_: object) -> dict[str, Any]:
            made = captured(conn)
            # The one thing of the answer that asking again does not give.
            return {"not_recorded": list(made.not_recorded) if isinstance(made, capture.Captured) else []}

        def render(conn: psycopg.Connection, result: dict[str, Any]) -> dict[str, Any]:
            return _answered(conn, who, captured(conn), result["not_recorded"])

        return writes.once(request, who, sent, work, render)

    @routes.post("/capture/parts/{part_id}")
    def change_part(
        request: Request,
        who: auth.Who,
        part_id: uuid.UUID,
        sent: Annotated[writes.Sent[PartAction], writes.body(PartAction)],
    ) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, _: str) -> dict[str, Any]:
            if sent.fields.action == "remove":
                capture.remove_part_in(conn, who.user_id, part_id, at, see_private=who.see_private)
            else:
                _confirm_in(conn, who, at, part_id, sent.fields)
            return {}

        def render(conn: psycopg.Connection, _: dict[str, Any]) -> dict[str, Any]:
            return _part_answer(conn, who, part_id)

        return writes.once(request, who, sent, work, render)

    return routes


def _confirm_in(conn: psycopg.Connection, who: auth.Caller, at: datetime, part_id: uuid.UUID, sent: PartAction) -> None:
    if (sent.above is None) != (sent.seen is None):
        raise ValueError("a choice above a balance says which balance was seen, and no other does")
    part = capture_store.part_in(conn, who.user_id, part_id)
    # Before the choice is read, so that a part on a private item is told apart from no other.
    if part.item_id:
        states.require_visible_in(conn, who.user_id, part.item_id, who.see_private)
    choice: capture.Choice = sent.choice
    if part.kind == "trip" and sent.choice is not None:
        choice = writes.read_day(sent.choice)
    capture.confirm_part_in(
        conn,
        who.user_id,
        part_id,
        at,
        choice,
        sent.above,
        sent.seen,
        see_private=who.see_private,
        toggles=False,
    )


def _part_answer(conn: psycopg.Connection, who: auth.Caller, part_id: uuid.UUID) -> dict[str, Any]:
    """The part as it is now, and the completion its payment made, which `undo-done` needs."""
    part = capture_store.part_in(conn, who.user_id, part_id)
    if part.item_id:
        states.require_visible_in(conn, who.user_id, part.item_id, who.see_private)
    shown = [part] if who.see_private else capture_store.visible_parts_in(conn, who.user_id, [part])
    answer = {"part": shapes.captured_part(shown[0]) if shown else {"id": str(part.id), "status": part.status}}
    completion = ledger.keyed_completion_in(conn, who.user_id, capture.entry_key(part.id))
    if completion:
        completion_id, item_id = completion
        try:
            states.require_visible_in(conn, who.user_id, item_id, who.see_private)
        except NotFound:
            return answer
        answer |= {"item_id": str(item_id), "completion_id": str(completion_id)}
    return answer


def _answered(
    conn: psycopg.Connection,
    who: auth.Caller,
    made: capture.Captured | capture.Proposed | capture.Answer,
    not_recorded: list[str],
) -> dict[str, Any]:
    if isinstance(made, capture.Answer):
        return {"kind": "answer"} | shapes.answer(made)
    parts = [shapes.captured_part(each) for each in made.parts]
    if isinstance(made, capture.Proposed):
        return {"kind": "offer", "parts": parts}
    item = views.get_in(conn, who.user_id, made.item_id, see_private=who.see_private).item
    return {
        "kind": "item",
        "item_id": str(item.id),
        "version": shapes.version(item.updated_at),
        "parts": parts,
        "not_recorded": not_recorded,
    }
