"""Making and editing items (spec-api.md section 6.3)."""

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import Field, model_validator

from brain import actions, api_requests, availability, follow_up, items, lists, states
from brain.api import auth, writes
from brain.errors import NotFound, Refused


class NewItem(writes.Body):
    title: str
    note: str | None = None
    category_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    urgent: bool = False
    private: bool = False


# What `null` takes away. No other field takes one.
_REMOVABLE = frozenset({"note", "category_id", "project_id"})


class ItemChange(writes.Versioned):
    """Only the fields sent are changed."""

    title: str | None = None
    note: str | None = None
    add_note: str | None = None
    category_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    urgent: bool | None = None
    private: bool | None = None

    @model_validator(mode="after")
    def _changes_are_in_form(self) -> ItemChange:
        changed = self.model_fields_set - {"version"}
        if not changed:
            raise ValueError("nothing to change")
        if {"note", "add_note"} <= changed:
            raise ValueError("a note is replaced or added to, not both")
        if any(getattr(self, name) is None for name in changed - _REMOVABLE):
            raise ValueError("only a note, a category and a project are taken away")
        # A blank note would otherwise remove it.
        if self.note is not None and not self.note.strip():
            raise ValueError("a note is blank")
        return self


class DateRole(writes.Versioned):
    role: str

    @model_validator(mode="after")
    def _names_a_date(self) -> DateRole:
        # Else removing an unknown role would answer as done.
        if self.role not in items.DATE_ROLES:
            raise ValueError("unknown date role")
        return self


class DateOn(DateRole):
    day: writes.Day


class PersonInRole(writes.Versioned):
    person_id: uuid.UUID
    role: str

    @model_validator(mode="after")
    def _names_a_role(self) -> PersonInRole:
        if self.role not in items.PERSON_ROLES:
            raise ValueError("unknown person role")
        return self


class OtherItem(writes.Versioned):
    item_id: uuid.UUID


class Awaited(writes.Versioned):
    item_id: uuid.UUID | None  # None stops the wait


class Pace(writes.Versioned):
    every: int | None  # both null: the default pace
    unit: str | None


class Repeat(writes.Versioned):
    every: int | None  # null with `unit`: it stops repeating
    unit: str | None
    repeat_from: str | None = Field(None, alias="from")
    up_to: int | None = None

    @model_validator(mode="after")
    def _says_what_it_counts_from(self) -> Repeat:
        if self.every is None:
            if self.repeat_from is not None or self.up_to is not None:
                raise ValueError("a repeat that ends counts from nothing")
        elif self.repeat_from is None:
            raise ValueError("a repeat says what it counts from")
        return self


class OnIgnore(writes.Versioned):
    on_ignore: str | None  # null goes back to asking


class Turns(writes.Versioned):
    days: int | None  # null ends the turns


class Moment(writes.Versioned):
    moment: str | None  # null clears it


class NeedsHome(writes.Versioned):
    needs_home: bool | None


# A change to a locked open item, at an instant.
Apply = Callable[[psycopg.Connection, datetime], object]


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

    def change_open(
        request: Request,
        who: auth.Caller,
        item_id: uuid.UUID,
        sent: writes.Sent,
        apply: Apply,
        other_id: uuid.UUID | None = None,
        waits: bool = False,
    ) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, _: str) -> dict[str, Any]:
            with actions.changing_item(
                conn,
                who.user_id,
                at,
                item_id,
                other_id=other_id,
                waits=waits,
                version=sent.fields.version,
                see_private=who.see_private,
            ):
                states.require_open(conn, who.user_id, item_id)
                apply(conn, at)
            return {"item_id": str(item_id)}

        def render(conn: psycopg.Connection, result: dict[str, Any]) -> dict[str, Any]:
            return writes.versioned(writes.item_of(conn, who, result))

        return writes.once(request, who, sent, work, render)

    @routes.patch("/items/{item_id}")
    def change(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[ItemChange], writes.body(ItemChange)],
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> None:
            _change_in(conn, who, at, item_id, sent.fields)

        # Before the item is looked at, so that the refusal tells nothing of it.
        actions.check_private_change(who.see_private, ["is_private"] if sent.fields.private is not None else [])
        return change_open(request, who, item_id, sent, apply)

    @routes.put("/items/{item_id}/dates")
    def set_date(
        request: Request, who: auth.Who, item_id: uuid.UUID, sent: Annotated[writes.Sent[DateOn], writes.body(DateOn)]
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> None:
            actions.set_day_in(conn, who.user_id, item_id, at, sent.fields.role, sent.fields.day)

        return change_open(request, who, item_id, sent, apply)

    @routes.delete("/items/{item_id}/dates")
    def remove_date(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[DateRole], writes.body(DateRole)],
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> None:
            actions.remove_day_in(conn, who.user_id, item_id, at, sent.fields.role)

        return change_open(request, who, item_id, sent, apply)

    @routes.put("/items/{item_id}/people")
    def add_person(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[PersonInRole], writes.body(PersonInRole)],
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> None:
            person_id, field = _person_in(conn, who, sent.fields)
            actions.give_in(conn, who.user_id, item_id, at, field, person_id, see_private=who.see_private)

        return change_open(request, who, item_id, sent, apply)

    @routes.delete("/items/{item_id}/people")
    def remove_person(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[PersonInRole], writes.body(PersonInRole)],
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> None:
            person_id, field = _person_in(conn, who, sent.fields)
            if person_id not in actions.held_entries(conn, who.user_id, item_id, field):
                return
            if actions.is_fixed(conn, who.user_id, item_id, field):
                raise Refused("fixed")
            actions.take_away_in(conn, who.user_id, item_id, at, field, person_id)

        return change_open(request, who, item_id, sent, apply)

    @routes.put("/items/{item_id}/links")
    def add_link(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[OtherItem], writes.body(OtherItem)],
    ) -> JSONResponse:
        other_id = sent.fields.item_id

        def apply(conn: psycopg.Connection, at: datetime) -> None:
            actions.link_in(conn, who.user_id, item_id, at, other_id)

        return change_open(request, who, item_id, sent, apply, other_id)

    @routes.delete("/items/{item_id}/links")
    def remove_link(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[OtherItem], writes.body(OtherItem)],
    ) -> JSONResponse:
        other_id = sent.fields.item_id

        def apply(conn: psycopg.Connection, at: datetime) -> None:
            actions.unlink_in(conn, who.user_id, item_id, at, other_id)

        return change_open(request, who, item_id, sent, apply, other_id)

    @routes.put("/items/{item_id}/waits-for")
    def set_wait(
        request: Request, who: auth.Who, item_id: uuid.UUID, sent: Annotated[writes.Sent[Awaited], writes.body(Awaited)]
    ) -> JSONResponse:
        awaited_id = sent.fields.item_id

        def apply(conn: psycopg.Connection, at: datetime) -> None:
            follow_up.set_wait_in(conn, who.user_id, item_id, at, awaited_id)

        return change_open(request, who, item_id, sent, apply, awaited_id, waits=True)

    @routes.put("/items/{item_id}/pace")
    def set_pace(
        request: Request, who: auth.Who, item_id: uuid.UUID, sent: Annotated[writes.Sent[Pace], writes.body(Pace)]
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> None:
            follow_up.set_pace_in(conn, who.user_id, item_id, at, sent.fields.every, sent.fields.unit)

        return change_open(request, who, item_id, sent, apply)

    @routes.put("/items/{item_id}/repeat")
    def set_repeat(
        request: Request, who: auth.Who, item_id: uuid.UUID, sent: Annotated[writes.Sent[Repeat], writes.body(Repeat)]
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> None:
            fields = sent.fields
            # What a repeat that ends counts from is read by nothing.
            follow_up.set_repeat_in(
                conn,
                who.user_id,
                item_id,
                at,
                fields.every,
                fields.unit,
                fields.repeat_from or follow_up.REPEAT_FROM[0],
                fields.up_to,
            )

        return change_open(request, who, item_id, sent, apply)

    @routes.put("/items/{item_id}/on-ignore")
    def set_on_ignore(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[OnIgnore], writes.body(OnIgnore)],
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> None:
            follow_up.set_on_ignore_in(conn, who.user_id, item_id, at, sent.fields.on_ignore)

        return change_open(request, who, item_id, sent, apply)

    @routes.put("/items/{item_id}/turns")
    def set_turns(
        request: Request, who: auth.Who, item_id: uuid.UUID, sent: Annotated[writes.Sent[Turns], writes.body(Turns)]
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> None:
            actions.set_turn_days_in(conn, who.user_id, item_id, at, sent.fields.days)

        return change_open(request, who, item_id, sent, apply)

    @routes.put("/items/{item_id}/moment")
    def set_moment(
        request: Request, who: auth.Who, item_id: uuid.UUID, sent: Annotated[writes.Sent[Moment], writes.body(Moment)]
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> None:
            availability.set_moment_in(conn, who.user_id, at, item_id, sent.fields.moment)

        return change_open(request, who, item_id, sent, apply)

    @routes.put("/items/{item_id}/needs-home")
    def set_needs_home(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[NeedsHome], writes.body(NeedsHome)],
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> None:
            actions.set_pause_choice_in(conn, who.user_id, item_id, at, sent.fields.needs_home)

        return change_open(request, who, item_id, sent, apply)

    return routes


def _person_in(conn: psycopg.Connection, who: auth.Caller, sent: PersonInRole) -> tuple[uuid.UUID, str]:
    """The person, seen by the key, and the field of the item they are in."""
    lists.require_visible_entry_in(conn, who.user_id, "person", sent.person_id, see_private=who.see_private)
    return sent.person_id, f"person_{sent.role}"


def _change_in(
    conn: psycopg.Connection, who: auth.Caller, at: datetime, item_id: uuid.UUID, fields: ItemChange
) -> None:
    changed = fields.model_fields_set
    content = {name: getattr(fields, name) for name in ("title", "note", "urgent") if name in changed}
    if fields.private is not None:
        content["is_private"] = fields.private
    if content:
        items.edit_in(conn, who.user_id, item_id, at, **content)
    if fields.add_note is not None:
        items.add_note_in(conn, who.user_id, item_id, at, fields.add_note)
    for kind, entry_id in (("category", fields.category_id), ("project", fields.project_id)):
        if f"{kind}_id" not in changed:
            continue
        if entry_id is not None:
            actions.give_in(conn, who.user_id, item_id, at, kind, entry_id, see_private=who.see_private)
            continue
        for held in actions.held_entries(conn, who.user_id, item_id, kind):
            actions.take_away_in(conn, who.user_id, item_id, at, kind, held)


def _require_listed(conn: psycopg.Connection, who: auth.Caller, kind: str, entry_id: uuid.UUID | None) -> None:
    """`NotFound` for an entry that is gone, archived or not seen by the key. None names no entry."""
    if entry_id is None:
        return
    listed = lists.entries_in(conn, who.user_id, kind, see_private=who.see_private)
    if entry_id not in {entry.id for entry in listed}:
        raise NotFound
