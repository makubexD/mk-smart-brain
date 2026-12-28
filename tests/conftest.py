"""PostgreSQL databases for the tests. Every DSN returned here is a superuser's."""

import os
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from brain.db.migrate import migrate
from brain.db.roles import create_roles, prepare_database
from seed import seed

USER_A, USER_B = uuid.UUID(int=1), uuid.UUID(int=2)
PASSWORDS = {role: f"{role}-test" for role in ("owner", "app", "ticker", "backup")}


def connect(database, role):
    """A connection to `database` as one of the application roles."""
    return psycopg.connect(make_conninfo(database, user=role, password=PASSWORDS[role]), autocommit=True)


def _set_up(dsn):
    with psycopg.connect(dsn) as conn:
        create_roles(conn, PASSWORDS)
        prepare_database(conn)


def _migrate(dsn):
    with connect(dsn, "owner") as conn:
        migrate(conn, None, datetime(2026, 1, 1, tzinfo=UTC))


def _server_dsn():
    dsn = os.environ.get("TEST_DSN")
    if not dsn:
        pytest.fail("TEST_DSN is not set; run: bash scripts/pg.sh uv run pytest -q", pytrace=False)
    return dsn


@contextmanager
def _created_database(name, template="template1"):
    server = _server_dsn()
    identifier = sql.Identifier(name)
    with psycopg.connect(server, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(identifier, sql.Identifier(template)))
    try:
        yield make_conninfo(server, dbname=name)
    finally:
        with psycopg.connect(server, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(identifier))


@pytest.fixture(scope="session")
def database():
    """Shared by the whole run."""
    with _created_database("brain_test") as dsn:
        _set_up(dsn)
        _migrate(dsn)
        yield dsn


def wait_until_blocked(admin, other) -> None:
    """Return once `other`, a future on a second connection, waits for a lock."""
    deadline = time.monotonic() + 10
    while not admin.execute("SELECT count(*) FROM pg_locks WHERE NOT granted").fetchone()[0]:
        assert time.monotonic() < deadline and not other.done(), "it did not wait"
        time.sleep(0.01)


@pytest.fixture(scope="session")
def _migrated_template():
    """The name of a database migrated once per run, to clone. Nothing may stay connected to it."""
    name = "brain_template"
    with _created_database(name) as dsn:
        _set_up(dsn)
        _migrate(dsn)
        yield name


@pytest.fixture
def bare_database():
    """A new database that nothing is ever run on."""
    with _created_database(f"brain_{uuid.uuid4().hex}") as dsn:
        yield dsn


@pytest.fixture
def empty_database(bare_database):
    """A new database with its roles and grants, and no tables."""
    _set_up(bare_database)
    return bare_database


@pytest.fixture
def fresh_database(_migrated_template):
    """An empty database with the migrations applied."""
    with _created_database(f"brain_{uuid.uuid4().hex}", _migrated_template) as dsn:
        # A clone does not copy database-level privileges.
        _set_up(dsn)
        yield dsn


@pytest.fixture
def seeded_database(fresh_database):
    """Users A and B, each with a row in every table."""
    with psycopg.connect(fresh_database) as conn:
        seed(conn, USER_A)
        seed(conn, USER_B)
    return fresh_database
