"""`/v1/money`, `/v1/money/held` and an item's money record (spec-api.md section 6)."""

import uuid
from datetime import datetime
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from brain import callbacks, ledger, money_actions
from brain.api import auth, database, shapes, writes
from brain.db.session import as_user

# The amounts of a record, by their name in a request.
_AMOUNTS = dict(zip(("total", "usual"), callbacks.FIELDS, strict=True))


class MoneyRecord(writes.Versioned):
    direction: str
    currency: str | None = None  # absent or null keeps the record's
    total: writes.Amount | None = None  # an amount left out is kept, and null clears it
    usual: writes.Amount | None = None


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

    return routes
