"""`/v1/today` and `/v1/items` (spec-api.md section 6)."""

import uuid
from datetime import date
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Query, Request

from brain import lists, views
from brain.api import auth, database, shapes
from brain.db.session import as_user


def router() -> APIRouter:
    routes = auth.v1_router()

    @routes.get("/today")
    def today(request: Request, who: auth.Who, asked: shapes.Paging) -> dict[str, Any]:
        at = request.app.state.clock.now()
        options = {"without_held": True, "see_private": who.see_private}

        def read(conn: psycopg.Connection) -> dict[str, Any]:
            with as_user(conn, who.user_id):
                found = views.today_in(conn, who.user_id, at, limit=asked.limit, offset=asked.offset, **options)
                total = views.count_today_in(conn, who.user_id, at, **options)
            return shapes.listed([shapes.item(each) for each in found], total, asked)

        return database.run(request, read)

    @routes.get("/items")
    def items(
        request: Request,
        who: auth.Who,
        asked: shapes.Paging,
        state: Literal["open", "done", "dropped"] = "open",
        category_id: uuid.UUID | None = None,
        project_id: uuid.UUID | None = None,
        person_id: uuid.UUID | None = None,
        first: Annotated[date | None, Query(alias="from")] = None,
        last: Annotated[date | None, Query(alias="to")] = None,
    ) -> dict[str, Any]:
        if (first is None) != (last is None):
            raise ValueError("`from` and `to` go together")
        at = request.app.state.clock.now()
        filters = {
            "state": state,
            "category_id": category_id,
            "project_id": project_id,
            "person_id": person_id,
            "between": None if first is None else (first, last),
            "without_held": True,
            "see_private": who.see_private,
        }

        def read(conn: psycopg.Connection) -> dict[str, Any]:
            with as_user(conn, who.user_id):
                for kind, entry_id in (("category", category_id), ("project", project_id), ("person", person_id)):
                    if entry_id is not None:
                        lists.require_visible_entry_in(conn, who.user_id, kind, entry_id, see_private=who.see_private)
                found = views.listing_in(conn, who.user_id, at, limit=asked.limit, offset=asked.offset, **filters)
                total = views.count_in(conn, who.user_id, **filters)
            return shapes.listed([shapes.item(each) for each in found], total, asked)

        return database.run(request, read)

    return routes
