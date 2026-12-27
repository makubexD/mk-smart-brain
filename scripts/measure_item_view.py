"""Times `GET /v1/items/{id}` with many open items: mentions read them all (plan-r1-api-reading.md step 12).

Run it on a disposable database: `bash scripts/pg.sh uv run python scripts/measure_item_view.py`.
"""

import asyncio
import os
import statistics
import time
import uuid
from datetime import UTC, datetime

import httpx
import psycopg
from psycopg.conninfo import make_conninfo

from brain import api_keys, availability, items
from brain.api import database
from brain.api.app import create_app
from brain.api.settings import ApiSettings
from brain.clock import FixedClock
from brain.db.migrate import migrate
from brain.db.roles import create_roles, prepare_database
from brain.db.session import as_user

OPEN_ITEMS = 2000
ROUNDS = 20
LIMIT_SECONDS = 0.3
NOW = datetime(2026, 3, 2, 14, 0, tzinfo=UTC)
_PASSWORDS = {role: f"{role}-measure" for role in ("owner", "app", "ticker", "backup")}
_NOTE = "Llevar los papeles de la casa al banco antes del viernes y preguntar por el recibo de la luz"


def _database() -> str:
    """A new database with its roles and tables, and its superuser DSN."""
    server = os.environ["TEST_DSN"]
    with psycopg.connect(server, autocommit=True) as conn:
        conn.execute("CREATE DATABASE brain_measure")
    dsn = make_conninfo(server, dbname="brain_measure")
    with psycopg.connect(dsn) as conn:
        create_roles(conn, _PASSWORDS)
        prepare_database(conn)
    with _connect(dsn, "owner") as conn:
        migrate(conn, None, NOW)
    return dsn


def _connect(dsn: str, role: str) -> psycopg.Connection:
    return psycopg.connect(make_conninfo(dsn, user=role, password=_PASSWORDS[role]), autocommit=True)


def _seed(dsn: str) -> tuple[uuid.UUID, str]:
    """An item that the others name, and a key to read it with."""
    user_id = uuid.uuid4()
    with psycopg.connect(dsn) as conn:
        conn.execute("INSERT INTO app_user (id, display_name, created_at) VALUES (%s, 'Test', %s)", [user_id, NOW])
    with _connect(dsn, "app") as conn, as_user(conn, user_id):
        availability.seed_week_in(conn, user_id, NOW)
        wanted = items.create_in(conn, user_id, NOW, "Renovar DNI").item_id
        for number in range(OPEN_ITEMS - 1):
            note = f"{_NOTE}, también renovar DNI" if number % 100 == 0 else _NOTE
            items.create_in(conn, user_id, NOW, f"Pendiente número {number}", note=note)
    with _connect(dsn, "owner") as conn, as_user(conn, user_id):
        key = api_keys.create_in(conn, user_id, NOW, "measure", False)
    return wanted, key


async def _times(dsn: str, item_id: uuid.UUID, key: str) -> list[float]:
    app_dsn = make_conninfo(dsn, user="app", password=_PASSWORDS["app"])
    settings = ApiSettings(app_dsn, 50, 200, 65536, 10, 30, 10, False)
    app = create_app(database.opener(settings), FixedClock(NOW), settings)
    headers = {"authorization": f"Bearer {key}"}
    seconds = []
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as client:
        for _ in range(ROUNDS):
            started = time.perf_counter()
            response = await client.get(f"/v1/items/{item_id}", headers=headers)
            seconds.append(time.perf_counter() - started)
            response.raise_for_status()
    print(f"mentions in the answer: {len(response.json().get('mentions', []))}")
    return seconds


def main() -> None:
    dsn = _database()
    item_id, key = _seed(dsn)
    median = statistics.median(asyncio.run(_times(dsn, item_id, key)))
    print(f"median of {ROUNDS} with {OPEN_ITEMS} open items: {median:.3f} s (limit {LIMIT_SECONDS} s)")


if __name__ == "__main__":
    main()
