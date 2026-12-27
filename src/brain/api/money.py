"""`/v1/money`, `/v1/money/held`, and an item's money record and entries (spec-api.md section 6)."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import model_validator

from brain import actions, api_requests, callbacks, items, ledger, lists, money_actions
from brain.api import auth, database, shapes, writes
from brain.db.session import as_user
from brain.errors import Refused

# The amounts of a record, by their name in a request.
_AMOUNTS = dict(zip(("total", "usual"), callbacks.FIELDS, strict=True))


class MoneyRecord(writes.Versioned):
    direction: str
    currency: str | None = None  # absent or null keeps the record's
    total: writes.Amount | None = None  # an amount left out is kept, and null clears it
    usual: writes.Amount | None = None


class NewEntry(writes.Versioned):
    type: str
    amount: writes.Amount
    currency: str | None = None  # absent or null is the record's
    occurred_on: writes.Day | None = None  # absent or null is today
    # The answer to an entry above what is left, with the revision the client saw.
    above: Literal["raise", "rest"] | None = None
    seen: int | None = None

    @model_validator(mode="after")
    def _above_says_what_was_seen(self) -> NewEntry:
        if (self.above is None) != (self.seen is None):
            raise ValueError("`above` and `seen` go together")
        if self.above is not None and (self.currency is not None or self.occurred_on is not None):
            raise ValueError("an entry above what is left is in the record's currency and of today")
        return self


class KeptFor(writes.Body):
    """Whose money is kept: a person, or a name."""

    person_id: uuid.UUID | None = None
    person: str | None = None
    choice: uuid.UUID | None = None  # which of the people of that name

    @model_validator(mode="after")
    def _names_one_person(self) -> KeptFor:
        if (self.person_id is None) == (self.person is None):
            raise ValueError("exactly one of `person_id` and `person`")
        if self.choice is not None and self.person is None:
            raise ValueError("`choice` goes with a name")
        return self


def router() -> APIRouter:
    routes = auth.v1_router()

    @routes.get("/money")
    def money(request: Request, who: auth.Who, asked: shapes.Paging) -> dict[str, Any]:
        def read(conn: psycopg.Connection) -> dict[str, Any]:
            with as_user(conn, who.user_id):
                summary = money_actions.summary_in(conn, who.user_id, see_private=who.see_private)
                balances = ledger.open_balances_in(conn, who.user_id, see_private=who.see_private)
            owned = [row for row in balances if row.direction != "held"]
            return {
                "totals": [shapes.total(*key, summed) for key, summed in sorted(summary.sums.items())],
                "without_amount": [str(item_id) for item_id in summary.missing],
                "open": shapes.listed(
                    [shapes.open_balance(row) for row in shapes.part(owned, asked)], len(owned), asked
                ),
            }

        return database.run(request, read)

    @routes.get("/money/held")
    def held(request: Request, who: auth.Who, asked: shapes.Paging) -> dict[str, Any]:
        def read(conn: psycopg.Connection) -> dict[str, Any]:
            with as_user(conn, who.user_id):
                balances = money_actions.held_in(conn, who.user_id, see_private=who.see_private)
            return shapes.listed([shapes.held(row) for row in shapes.part(balances, asked)], len(balances), asked)

        return database.run(request, read)

    @routes.put("/items/{item_id}/money")
    def put_record(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[MoneyRecord], writes.body(MoneyRecord)],
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> None:
            fields = sent.fields
            amounts = {
                field: getattr(fields, name) for name, field in _AMOUNTS.items() if name in fields.model_fields_set
            }
            money_actions.put_record_in(conn, who.user_id, item_id, at, fields.direction, fields.currency, amounts)

        return writes.change_open(request, who, item_id, sent, apply)

    @routes.delete("/items/{item_id}/money")
    def remove_record(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[writes.Versioned], writes.body(writes.Versioned)],
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> None:
            money_actions.remove_record_in(conn, who.user_id, item_id, at)

        return writes.change_open(request, who, item_id, sent, apply)

    @routes.post("/items/{item_id}/entries")
    def add_entry(
        request: Request,
        who: auth.Who,
        item_id: uuid.UUID,
        sent: Annotated[writes.Sent[NewEntry], writes.body(NewEntry)],
    ) -> JSONResponse:
        def apply(conn: psycopg.Connection, at: datetime) -> dict[str, str | None]:
            fields, user_id = sent.fields, who.user_id
            if fields.type not in ledger.entry_types_in(conn, user_id, item_id):
                raise Refused("not_taken")
            key = api_requests.derived_key(who.key_id, sent.key)
            if fields.above is None:
                recorded = ledger.record_in(
                    conn, user_id, item_id, at, fields.type, fields.amount, key, fields.currency, fields.occurred_on
                )
            else:
                raising = fields.above == "raise"
                recorded = money_actions.pay_above_in(
                    conn, user_id, item_id, at, fields.type, fields.amount, fields.seen, raising, key
                )
            completion_id = recorded.completion_id
            return {
                "entry_id": str(recorded.entry_id),
                "completion_id": None if completion_id is None else str(completion_id),
            }

        return writes.change_open(request, who, item_id, sent, apply)

    @routes.post("/entries/{entry_id}/reverse")
    def reverse_entry(
        request: Request,
        who: auth.Who,
        entry_id: uuid.UUID,
        sent: Annotated[writes.Sent[writes.Versioned], writes.body(writes.Versioned)],
    ) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, value: str) -> dict[str, Any]:
            user_id = who.user_id
            item_id = ledger.item_of_entry_in(conn, user_id, entry_id)
            # The item may be closed: reversing what closed it opens it.
            with actions.changing_item(
                conn, user_id, at, item_id, version=sent.fields.version, see_private=who.see_private
            ):
                key = api_requests.derived_key(who.key_id, value)
                recorded = money_actions.reverse_shown_in(
                    conn, user_id, item_id, entry_id, at, key, see_private=who.see_private
                )
            return {"item_id": str(item_id), "entry_id": str(recorded.entry_id)}

        def render(conn: psycopg.Connection, result: dict[str, Any]) -> dict[str, Any]:
            return writes.versioned(writes.item_of(conn, who, result)) | {"entry_id": result["entry_id"]}

        return writes.once(request, who, sent, work, render)

    @routes.post("/money/held")
    def keep_held(
        request: Request, who: auth.Who, sent: Annotated[writes.Sent[KeptFor], writes.body(KeptFor)]
    ) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, value: str) -> dict[str, Any]:
            user_id, fields, see_private = who.user_id, sent.fields, who.see_private
            # Before the item lock, as `take_in` asks.
            lists.take_turns_adding(conn, user_id)
            if fields.person_id is None:
                person_id = lists.take_in(
                    conn, user_id, "person", fields.person, fields.choice, see_private=see_private
                )
            else:
                person_id = fields.person_id
                lists.require_visible_entry_in(conn, user_id, "person", person_id, see_private=see_private)
                lists.restore_in(conn, user_id, "person", person_id)
            title = money_actions.held_title_in(conn, user_id, person_id)
            source_key = items.source_key(api_requests.CHANNEL, api_requests.message_id(who.key_id, value), 0)
            item_id = money_actions.held_item_in(
                conn, user_id, at, person_id, source_key, title, see_private=see_private
            )
            if item_id is None:
                raise Refused("not_open")
            return {"item_id": str(item_id)}

        def render(conn: psycopg.Connection, result: dict[str, Any]) -> dict[str, Any]:
            return writes.versioned(writes.item_of(conn, who, result))

        return writes.once(request, who, sent, work, render)

    return routes
