"""Making and editing items (spec-api.md section 6.3)."""

import uuid
from datetime import datetime
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from brain import actions, api_requests, items, lists
from brain.api import auth, writes
from brain.errors import NotFound


class NewItem(writes.Body):
    title: str
    note: str | None = None
    category_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    urgent: bool = False
    private: bool = False


def router() -> APIRouter:
    routes = auth.v1_router()

    @routes.post("/items")
    def create(
        request: Request, who: auth.Who, sent: Annotated[writes.Sent[NewItem], writes.body(NewItem)]
    ) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, value: str) -> dict[str, Any]:
            fields = sent.fields
            actions.check_private_change(who.see_private, ["is_private"] if fields.private else [])
            _require_listed(conn, who, "category", fields.category_id)
            _require_listed(conn, who, "project", fields.project_id)
            # The source key is what `api_requests.used_in` looks for once the request is forgotten.
            message_id = api_requests.message_id(who.key_id, value)
            made = items.create_in(
                conn,
                who.user_id,
                at,
                fields.title,
                note=fields.note,
                category_id=fields.category_id,
                project_id=fields.project_id,
                urgent=fields.urgent,
                is_private=fields.private,
                source_key=items.source_key(api_requests.CHANNEL, message_id, 0),
            )
            return {"item_id": str(made.item_id)}

        def render(conn: psycopg.Connection, result: dict[str, Any]) -> dict[str, Any]:
            return writes.versioned(writes.item_of(conn, who, result))

        return writes.once(request, who, sent, work, render)

    return routes


def _require_listed(conn: psycopg.Connection, who: auth.Caller, kind: str, entry_id: uuid.UUID | None) -> None:
    """`NotFound` for an entry that is gone, archived or not seen by the key. None names no entry."""
    if entry_id is None:
        return
    listed = lists.entries_in(conn, who.user_id, kind, see_private=who.see_private)
    if entry_id not in {entry.id for entry in listed}:
        raise NotFound
