"""`/v1/week` (spec-api.md section 6): what `/semana` shows, but the trips."""

import re
from datetime import datetime, time
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BeforeValidator

from brain import availability, calendar_store, follow_up_store, schedule
from brain.api import auth, database, shapes, writes
from brain.db.session import as_user
from brain.errors import NotFound

_TIME = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")


def _time(value: object) -> time:
    if not isinstance(value, str) or not _TIME.fullmatch(value):
        raise ValueError("a time is HH:MM")
    return time.fromisoformat(value)


Time = Annotated[time, BeforeValidator(_time)]


class NewBlock(writes.Body):
    weekdays: list[int]  # 1 is Monday; `replace_blocks_in` checks them
    starts: Time
    ends: Time


class NewBlocks(writes.Body):
    version: str  # of the week as it was read
    blocks: list[NewBlock]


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

    return routes
