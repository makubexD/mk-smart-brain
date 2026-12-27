"""`/v1/money` and `/v1/money/held` (spec-api.md section 6)."""

from typing import Any

import psycopg
from fastapi import APIRouter, Request

from brain import ledger, money_actions
from brain.api import auth, database, shapes
from brain.db.session import as_user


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

    return routes
