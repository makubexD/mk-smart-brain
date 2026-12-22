import os
import uuid
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

DSN = os.environ["SPIKE_DSN"]
HERE = Path(__file__).parent
A, B = uuid.uuid4(), uuid.uuid4()
RLS = "42501"  # insufficient_privilege: both a policy violation and a missing grant

ENTRY = (
    "INSERT INTO ledger_entry (user_id, commitment_id, entry_type, amount, currency, idempotency_key)"
    " VALUES (%s, %s, %s, %s, 'PEN', gen_random_uuid()::text)"
)
COMMITMENT = "INSERT INTO commitment (user_id, kind, currency) VALUES (%s, 'receivable', 'PEN') RETURNING id"


def connect(role):
    return psycopg.connect(make_conninfo(DSN, user=role, password="spike"), autocommit=True)


@contextmanager
def as_user(conn, user):
    with conn.transaction():
        conn.execute("SELECT set_config('app.user_id', %s, true)", (str(user),))
        yield conn


def create(conn, user, amount):
    with as_user(conn, user):
        commitment = conn.execute(COMMITMENT, (user,)).fetchone()[0]
        conn.execute(ENTRY, (user, commitment, "principal", amount))
    return commitment


@pytest.fixture(scope="session", autouse=True)
def schema():
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        conn.execute((HERE.parent / "ledger" / "schema.sql").read_text())
        conn.execute((HERE / "schema.sql").read_text())


@pytest.fixture(scope="session")
def data(schema):
    with connect("app") as conn:
        return {A: create(conn, A, 500), B: create(conn, B, 70)}


@pytest.fixture
def app(data):
    with connect("app") as conn:
        yield conn


def visible(conn):
    return tuple(
        sorted(row[0] for row in conn.execute(f"SELECT {column} FROM {table}"))
        for table, column in (
            ("commitment", "id"),
            ("ledger_entry", "commitment_id"),
            ("commitment_balance", "commitment_id"),
        )
    )


def rejects(conn, user, sql, params, sqlstates=(RLS,)):
    with pytest.raises(psycopg.Error) as error:
        with as_user(conn, user):
            conn.execute(sql, params)
    assert error.value.sqlstate in sqlstates


def test_roles_are_not_superuser(data):
    with psycopg.connect(DSN) as conn:
        rows = conn.execute(
            "SELECT rolname, rolsuper, rolbypassrls FROM pg_roles"
            " WHERE rolname IN ('owner', 'app', 'ticker') ORDER BY rolname"
        ).fetchall()
    assert rows == [("app", False, False), ("owner", False, False), ("ticker", False, True)]


def test_user_sees_only_own_rows(app, data):  # case 1
    with as_user(app, A):
        assert visible(app) == ([data[A]], [data[A]], [data[A]])


def test_update_of_another_users_commitment(app, data):  # case 2
    with as_user(app, B):
        cursor = app.execute("UPDATE commitment SET status = 'written_off' WHERE id = %s", (data[A],))
        assert cursor.rowcount == 0


def test_insert_as_another_user(app, data):  # case 3
    rejects(app, B, COMMITMENT, (A,))
    rejects(app, B, ENTRY, (A, data[A], "repayment", 1))


def test_entry_on_another_users_commitment(app, data):  # case 4
    # the trigger cannot see the row, so the composite foreign key is what rejects
    rejects(app, B, ENTRY, (B, data[A], "repayment", 1), sqlstates=("23503",))


def test_no_user_set(app):  # case 5
    assert visible(app) == ([], [], [])


def test_setting_ends_with_the_transaction(app):  # case 6
    with as_user(app, A):
        assert visible(app) != ([], [], [])
    assert visible(app) == ([], [], [])


def test_ticker_reads_all_and_writes_nothing(data):  # case 7
    with connect("ticker") as ticker:
        for seen in visible(ticker):
            assert {data[A], data[B]} <= set(seen)
        rejects(ticker, A, COMMITMENT, (A,))
        rejects(ticker, A, ENTRY, (A, data[A], "repayment", 1))
        rejects(ticker, A, "UPDATE commitment SET status = 'settled'", ())


def test_owner_without_user_sees_nothing(data):  # case 8
    with connect("owner") as owner:
        assert visible(owner) == ([], [], [])


def test_cannot_hand_a_commitment_to_another_user(app, data):  # case 9
    rejects(app, A, "UPDATE commitment SET user_id = %s WHERE id = %s", (B, data[A]))


def test_app_can_settle(app):  # case 10
    user = uuid.uuid4()
    commitment = create(app, user, 120)
    with as_user(app, user):
        app.execute(ENTRY, (user, commitment, "repayment", 120))
        status = app.execute("SELECT status FROM commitment WHERE id = %s", (commitment,)).fetchone()[0]
    assert status == "settled"
