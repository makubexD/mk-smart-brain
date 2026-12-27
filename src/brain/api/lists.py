"""`/v1/categories`, `/projects` and `/people` (spec-api.md section 6). A list leaves archived entries out."""

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from brain import lists
from brain.api import auth, database, shapes, writes
from brain.db.session import as_user


class NewName(writes.Body):
    name: str


class NewPerson(NewName):
    choice: uuid.UUID | None = None  # which of the people of that name


# Each path, the kind of its entries, what it tells of one, and what adding one is asked with.
_LISTS = (
    ("/categories", "category", shapes.named, NewName),
    ("/projects", "project", shapes.named, NewName),
    ("/people", "person", shapes.listed_person, NewPerson),
)


# A change to one entry, at an instant.
Change = Callable[[psycopg.Connection, uuid.UUID, str, uuid.UUID, datetime], None]


def _remove_category(conn: psycopg.Connection, user_id: uuid.UUID, _: str, entry_id: uuid.UUID, at: datetime) -> None:
    lists.remove_category_in(conn, user_id, entry_id, at)


def _restore(conn: psycopg.Connection, user_id: uuid.UUID, kind: str, entry_id: uuid.UUID, _: datetime) -> None:
    lists.restore_in(conn, user_id, kind, entry_id)


# A category is deleted. A project or a person is archived, as their past items name them.
_REMOVE: dict[str, Change] = {"category": _remove_category, "project": lists.archive_in, "person": lists.archive_in}


def router() -> APIRouter:
    routes = auth.v1_router()
    for path, kind, shape, model in _LISTS:
        routes.add_api_route(path, _route(kind, shape), methods=["GET"], name=kind)
        routes.add_api_route(path, _add_route(kind, model), methods=["POST"], name=f"add_{kind}")
        entry_path = f"{path}/{{entry_id}}"
        routes.add_api_route(entry_path, _change_route(kind, _REMOVE[kind]), methods=["DELETE"], name=f"remove_{kind}")
        if kind != "category":
            restore = f"{entry_path}/restore"
            routes.add_api_route(restore, _change_route(kind, _restore), methods=["POST"], name=f"restore_{kind}")
    return routes


def _route(kind: str, shape: Callable[[lists.Entry], dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    def read_list(request: Request, who: auth.Who, asked: shapes.Paging) -> dict[str, Any]:
        def read(conn: psycopg.Connection) -> dict[str, Any]:
            with as_user(conn, who.user_id):
                entries = lists.entries_in(conn, who.user_id, kind, see_private=who.see_private)
            return shapes.listed([shape(each) for each in shapes.part(entries, asked)], len(entries), asked)

        return database.run(request, read)

    return read_list


def _add_route(kind: str, model: type[NewName]) -> Callable[..., JSONResponse]:
    """The entry of a name: the one there is, restored if archived, or a new one."""

    def add_entry(
        request: Request, who: auth.Who, sent: Annotated[writes.Sent[model], writes.body(model)]
    ) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, _: str) -> dict[str, Any]:
            choice = getattr(sent.fields, "choice", None)
            entry_id = lists.take_in(conn, who.user_id, kind, sent.fields.name, choice, see_private=who.see_private)
            return {"id": str(entry_id)}

        def render(conn: psycopg.Connection, result: dict[str, Any]) -> dict[str, Any]:
            entry_id = uuid.UUID(result["id"])
            lists.require_visible_entry_in(conn, who.user_id, kind, entry_id, see_private=who.see_private)
            return result

        return writes.once(request, who, sent, work, render)

    return add_entry


def _change_route(kind: str, change: Change) -> Callable[..., JSONResponse]:
    def change_entry(
        request: Request,
        who: auth.Who,
        entry_id: uuid.UUID,
        sent: Annotated[writes.Sent[writes.Body], writes.body(writes.Body)],
    ) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, _: str) -> dict[str, Any]:
            lists.require_visible_entry_in(conn, who.user_id, kind, entry_id, see_private=who.see_private)
            change(conn, who.user_id, kind, entry_id, at)
            return {"id": str(entry_id)}

        # A repeat is answered without looking: a removed entry is gone.
        return writes.once(request, who, sent, work, lambda _, result: result)

    return change_entry
