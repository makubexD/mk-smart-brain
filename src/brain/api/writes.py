"""What every write under `/v1` does around its operation (spec-api.md sections 4 and 5).

A route takes its body from `body(Model)`, which runs after the key of the request is checked, and answers with
`once`, so that a repeat of a request changes nothing.
"""

import hashlib
import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

import psycopg
from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, BeforeValidator, ConfigDict

from brain import actions, api_requests, errors, states, views
from brain.api import auth, database, shapes
from brain.db.session import as_user

FIRST_DAY, LAST_DAY = date(1900, 1, 1), date(9000, 12, 31)
_AMOUNT = re.compile(r"-?[0-9]{1,15}(\.[0-9]{1,4})?")
_DONE = 200  # every write that succeeds


def _text(value: object) -> str:
    # A `TypeError` out of a validator would be a 500.
    if not isinstance(value, str):
        raise ValueError("it is written as a text")
    return value


def _instant(value: object) -> datetime:
    instant = datetime.fromisoformat(_text(value))
    if instant.utcoffset() is None:
        raise ValueError("an instant has its offset")
    return instant


def read_day(value: object) -> date:
    text = _text(value)
    day = date.fromisoformat(text)
    # `fromisoformat` takes other forms too.
    if day.isoformat() != text or not FIRST_DAY <= day <= LAST_DAY:
        raise ValueError(f"a day is YYYY-MM-DD from {FIRST_DAY} to {LAST_DAY}")
    return day


def _amount(value: object) -> Decimal:
    text = _text(value)
    if not _AMOUNT.fullmatch(text):
        raise ValueError("an amount is a decimal number")
    return Decimal(text)


Day = Annotated[date, BeforeValidator(read_day)]
Amount = Annotated[Decimal, BeforeValidator(_amount)]


class Body(BaseModel):
    """The base of every request body: an unknown field is refused, and no value is read as another type."""

    model_config = ConfigDict(extra="forbid", strict=True)


class Versioned(Body):
    """A change to an item, with its `version` as it was read."""

    version: Annotated[datetime, BeforeValidator(_instant)]


@dataclass(frozen=True)
class Sent[T: Body]:
    """What one request asked."""

    key: str  # its `Idempotency-Key`
    fields: T
    request_hash: bytes  # of everything that makes it this request and not another


def _hash(method: str, path: str, raw: bytes) -> bytes:
    canonical = json.dumps([method, path, json.loads(raw)], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).digest()


def body[T: Body](model: type[T]) -> Any:
    """The dependency that reads a request: first its `Idempotency-Key`, then its body."""

    async def read(request: Request) -> Sent[T]:
        key = request.headers.get("idempotency-key", "")
        if not api_requests.well_formed(key):
            raise ValueError("the Idempotency-Key is missing or out of form")
        raw = await request.body() or b"{}"
        fields = model.model_validate_json(raw)
        return Sent(key, fields, _hash(request.method, request.url.path, raw))

    return Depends(read)


def once[T: Body](
    request: Request,
    who: auth.Caller,
    sent: Sent[T],
    work: Callable[[psycopg.Connection, datetime, str], dict[str, Any]],
    render: Callable[[psycopg.Connection, dict[str, Any]], dict[str, Any]],
) -> JSONResponse:
    """Run `work(conn, at, idempotency_key)` unless this request already ran, and answer `render(conn, result)`.

    Both run in one transaction of the user. `result` is what `work` returned, stored for a repeat: only ids and what
    cannot be read back, since `render` reads the rest fresh.
    """
    at = request.app.state.clock.now()
    keep_days = request.app.state.settings.request_keep_days
    user_id, key_id = who.user_id, who.key_id

    def write(conn: psycopg.Connection) -> JSONResponse:
        with as_user(conn, user_id):
            # Before every other lock, so it adds no lock cycle.
            api_requests.lock_in(conn, user_id, key_id, sent.key)
            stored = api_requests.find_in(conn, user_id, key_id, sent.key)
            if stored:
                if stored.request_hash != sent.request_hash:
                    raise errors.Refused("key_reused")
                return JSONResponse(render(conn, stored.result), stored.status)
            # The request was forgotten: running it again would answer as done and do nothing.
            if api_requests.used_in(conn, user_id, key_id, sent.key):
                raise errors.Refused("key_reused")
            result = work(conn, at, sent.key)
            api_requests.add_in(conn, user_id, key_id, sent.key, sent.request_hash, _DONE, result, at)
            api_requests.prune_in(conn, user_id, at, keep_days)
            return JSONResponse(render(conn, result), _DONE)

    try:
        return database.run(request, write)
    except errors.HeldOpen as error:
        raise errors.HeldOpen(_shown(request, who, error.item_id)) from None


def change_open[T: Versioned](
    request: Request,
    who: auth.Caller,
    item_id: uuid.UUID,
    sent: Sent[T],
    apply: Callable[[psycopg.Connection, datetime], dict[str, str | None] | None],
    other_id: uuid.UUID | None = None,
    waits: bool = False,
    schedule: bool = False,
) -> JSONResponse:
    """`apply` a change to the open item, locked and checked against its version, and answer its new version with
    what `apply` returned.
    """

    def work(conn: psycopg.Connection, at: datetime, _: str) -> dict[str, Any]:
        with actions.changing_item(
            conn,
            who.user_id,
            at,
            item_id,
            other_id=other_id,
            waits=waits,
            schedule=schedule,
            version=sent.fields.version,
            see_private=who.see_private,
        ):
            states.require_open(conn, who.user_id, item_id)
            made = apply(conn, at)
        return {"item_id": str(item_id)} | (made or {})

    def render(conn: psycopg.Connection, result: dict[str, Any]) -> dict[str, Any]:
        made = {name: value for name, value in result.items() if name != "item_id"}
        return versioned(item_of(conn, who, result)) | made

    return once(request, who, sent, work, render)


def item_of(conn: psycopg.Connection, who: auth.Caller, result: dict[str, Any]) -> views.Item:
    """The item of a result's `item_id` as it is now. `NotFound` if the key can no longer see it."""
    return views.get_in(conn, who.user_id, uuid.UUID(result["item_id"]), see_private=who.see_private).item


def versioned(item: views.Item) -> dict[str, Any]:
    """What every write to an item answers."""
    return {"id": str(item.id), "version": shapes.version(item.updated_at)}


def _shown(request: Request, who: auth.Caller, item_id: uuid.UUID) -> uuid.UUID | None:
    """The item's id, or None when the key may not see it."""

    def read(conn: psycopg.Connection) -> uuid.UUID | None:
        with as_user(conn, who.user_id):
            try:
                states.require_visible_in(conn, who.user_id, item_id, who.see_private)
            except errors.NotFound:
                return None
        return item_id

    return database.run(request, read)
