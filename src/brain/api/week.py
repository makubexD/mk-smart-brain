"""`/v1/week` (spec-api.md section 6): what `/semana` shows, but the trips."""

from typing import Any

import psycopg
from fastapi import APIRouter, Request

from brain import availability, follow_up_store
from brain.api import auth, database, shapes
from brain.db.session import as_user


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

    return routes
