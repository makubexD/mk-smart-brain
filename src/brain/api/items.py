"""`/v1/today`, `/v1/items` and one item with its money history (spec-api.md section 6)."""

import uuid
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Query, Request
from starlette.exceptions import HTTPException

from brain import calendar_store, follow_up, ledger, lists, messages, occurrences, views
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
        first: Annotated[shapes.Date | None, Query(alias="from")] = None,
        last: Annotated[shapes.Date | None, Query(alias="to")] = None,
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

    @routes.get("/items/{item_id}")
    def item(request: Request, who: auth.Who, item_id: uuid.UUID) -> dict[str, Any]:
        at = request.app.state.clock.now()

        def read(conn: psycopg.Connection) -> dict[str, Any]:
            with as_user(conn, who.user_id):
                return _full_item(conn, who, at, item_id)

        return database.run(request, read)

    @routes.get("/items/{item_id}/history")
    def history(request: Request, who: auth.Who, asked: shapes.Paging, item_id: uuid.UUID) -> dict[str, Any]:
        def read(conn: psycopg.Connection) -> dict[str, Any]:
            with as_user(conn, who.user_id):
                # First: `has_money_in` checks no visibility.
                views.item_in(conn, who.user_id, item_id, see_private=who.see_private)
                if not ledger.has_money_in(conn, who.user_id, item_id):
                    raise HTTPException(409)
                entries = ledger.history_in(conn, who.user_id, item_id, see_private=who.see_private)
            return shapes.listed([shapes.entry(each) for each in shapes.part(entries, asked)], len(entries), asked)

        return database.run(request, read)

    return routes


def _full_item(conn: psycopg.Connection, who: auth.Caller, at: datetime, item_id: uuid.UUID) -> dict[str, Any]:
    """An item with everything on it. The caller holds the user's transaction."""
    user_id, see_private = who.user_id, who.see_private
    # The item is read before the rest, so a later change is never taken for one the version covers.
    view = views.get_in(conn, user_id, item_id, see_private=see_private)
    found = view.item
    zone = calendar_store.zone_of(conn, user_id)
    balance = revision = None
    if ledger.has_money_in(conn, user_id, item_id):
        # Before the balance: read after it, an entry written in between would let `seen` accept a balance nobody saw.
        revision = ledger.revision_in(conn, user_id, item_id)
        balance = ledger.balance_in(conn, user_id, item_id, see_private=see_private)
    rules = calendar_store.item_rules_in(conn, user_id, item_id)
    reminder, choices, unpaid = None, (), ()
    if found.state == "open":
        reminder = follow_up.next_reminder_in(conn, user_id, item_id, see_private=see_private)
        choices = follow_up.snooze_choices_in(conn, user_id, at)
        unpaid = occurrences.unpaid_dates(conn, user_id, item_id, at)
    contacts = messages.contacts_in(conn, user_id, item_id)
    links = messages.links_of(conn, user_id, contacts, found.title, found.is_private)
    return shapes.item(replace(found, overdue=views.is_overdue(found, zone.key, at))) | {
        "note": found.note,
        "people": [shapes.person(contact, each) for contact, each in zip(contacts, links, strict=True)],
        "money": None if balance is None else shapes.money(balance, revision),
        "links": [shapes.linked(other) for other in view.links],
        "mentions": [str(other.id) for other in view.mentions],
        **shapes.rhythm(follow_up.rhythm_in(conn, user_id, item_id, see_private=see_private)),
        "moment": rules.moment,
        "needs_home": rules.needs_home,
        "next_reminder": None if reminder is None else reminder.isoformat(),
        "snooze_choices": list(choices),
        "unpaid_dates": [day.isoformat() for day in unpaid],
    }
