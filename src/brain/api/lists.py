"""`/v1/categories`, `/projects` and `/people` (spec-api.md section 6). Archived entries are left out."""

from collections.abc import Callable
from typing import Any

import psycopg
from fastapi import APIRouter, Request

from brain import lists
from brain.api import auth, database, shapes
from brain.db.session import as_user

# Each path, the kind of its entries, and what it tells of one.
_LISTS = (
    ("/categories", "category", shapes.named),
    ("/projects", "project", shapes.named),
    ("/people", "person", shapes.listed_person),
)


def router() -> APIRouter:
    routes = auth.v1_router()
    for path, kind, shape in _LISTS:
        routes.add_api_route(path, _route(kind, shape), methods=["GET"], name=kind)
    return routes


def _route(kind: str, shape: Callable[[lists.Entry], dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    def read_list(request: Request, who: auth.Who, asked: shapes.Paging) -> dict[str, Any]:
        def read(conn: psycopg.Connection) -> dict[str, Any]:
            with as_user(conn, who.user_id):
                entries = lists.entries_in(conn, who.user_id, kind, see_private=who.see_private)
            return shapes.listed([shape(each) for each in shapes.part(entries, asked)], len(entries), asked)

        return database.run(request, read)

    return read_list
