"""`POST /v1/capture` (spec-api.md section 6.2): a text in plain Spanish, as if written to the bot."""

from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from brain import api_requests, capture, views
from brain.api import auth, shapes, writes


class Text(writes.Body):
    text: str


def router() -> APIRouter:
    routes = auth.v1_router()

    @routes.post("/capture")
    def capture_text(
        request: Request, who: auth.Who, sent: Annotated[writes.Sent[Text], writes.body(Text)]
    ) -> JSONResponse:
        at = request.app.state.clock.now()

        def captured(conn: psycopg.Connection) -> capture.Captured | capture.Proposed | capture.Answer:
            """What the text makes. Asked again, it gives what it made and makes nothing."""
            message_id = f"{who.key_id}:{sent.key}"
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

    return routes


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
