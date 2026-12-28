"""`/v1/week` and `/v1/days-off` (spec-api.md section 6): what `/semana` shows, but the trips."""

import re
import uuid
from datetime import datetime, time
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BeforeValidator, Field

from brain import availability, calendar_store, follow_up_store, schedule
from brain.api import auth, database, shapes, writes
from brain.db.session import as_user
from brain.errors import NotFound

_TIME = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
# A kind has one block a weekday at most.
_WEEKDAYS = 7


def _time(value: object) -> time:
    if not isinstance(value, str) or not _TIME.fullmatch(value):
        raise ValueError("a time is HH:MM")
    return time.fromisoformat(value)


Time = Annotated[time, BeforeValidator(_time)]


class NewBlock(writes.Body):
    weekdays: list[int] = Field(max_length=_WEEKDAYS)  # 1 is Monday; `replace_blocks_in` checks them
    starts: Time
    ends: Time


class NewBlocks(writes.Body):
    version: str  # of the week as it was read
    blocks: list[NewBlock] = Field(max_length=_WEEKDAYS)


class NewDays(writes.Body):
    kind: str  # "off" or "work", which `add_day_in` checks
    first_day: writes.Day
    last_day: writes.Day | None = None  # absent or null is the first day


def router() -> APIRouter:
    routes = auth.v1_router()

    @routes.get("/week")
    def read_week(request: Request, who: auth.Who, asked: shapes.Paging) -> dict[str, Any]:
        def read(conn: psycopg.Connection) -> dict[str, Any]:
            at = request.app.state.clock.now()
            with as_user(conn, who.user_id):
                found = availability.week_in(conn, who.user_id, at, follow_up_store.holidays_listed())
            holiday = found.next_holiday
            return {
                "version": availability.week_version(found.blocks),
                "blocks": [shapes.block(each) for each in found.blocks],
                "days": [shapes.day_change(each) for each in shapes.part(found.days, asked)],
                "next_holiday": None if holiday is None else {"day": holiday[0].isoformat(), "name": holiday[1]},
                "missing_years": found.missing_years,
                "total": len(found.days),
                "limit": asked.limit,
                "offset": asked.offset,
            }

        return database.run(request, read)

    @routes.put("/week/{kind}")
    def replace_week(
        request: Request, who: auth.Who, kind: str, sent: Annotated[writes.Sent[NewBlocks], writes.body(NewBlocks)]
    ) -> JSONResponse:
        if kind not in calendar_store.KINDS:
            raise NotFound

        def work(conn: psycopg.Connection, at: datetime, _: str) -> dict[str, Any]:
            blocks = [schedule.Block(kind, tuple(b.weekdays), b.starts, b.ends) for b in sent.fields.blocks]
            availability.replace_blocks_in(conn, who.user_id, at, kind, blocks, sent.fields.version)
            return {}

        def render(conn: psycopg.Connection, _: dict[str, Any]) -> dict[str, Any]:
            blocks = calendar_store.blocks_of(conn, who.user_id)
            return {"version": availability.week_version(blocks), "blocks": [shapes.block(each) for each in blocks]}

        return writes.once(request, who, sent, work, render)

    @routes.post("/days-off")
    def add_days(
        request: Request, who: auth.Who, sent: Annotated[writes.Sent[NewDays], writes.body(NewDays)]
    ) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, _: str) -> dict[str, Any]:
            days = sent.fields
            # Held while the days are checked, so that the zone cannot change before they are written.
            follow_up_store.schedule_lock(conn, who.user_id)
            availability.require_to_come(conn, who.user_id, at, days.last_day or days.first_day)
            added = availability.add_day_in(conn, who.user_id, at, days.kind, days.first_day, days.last_day)
            return {"id": str(added.id)}

        return writes.once(request, who, sent, work, lambda _, result: result)

    @routes.delete("/days-off/{day_id}")
    def remove_days(
        request: Request,
        who: auth.Who,
        day_id: uuid.UUID,
        sent: Annotated[writes.Sent[writes.Body], writes.body(writes.Body)],
    ) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, _: str) -> dict[str, Any]:
            availability.remove_coming_day_in(conn, who.user_id, at, day_id)
            return {"id": str(day_id)}

        return writes.once(request, who, sent, work, lambda _, result: result)

    return routes
