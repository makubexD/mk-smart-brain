"""spec-api.md section 5: what the database lets each role do with a remembered request."""

import psycopg
import pytest

from brain.db.checks import check_row_security
from conftest import USER_A, USER_B, connect
from seed import AT, row_id

INSERT = (
    "INSERT INTO api_request (user_id, key_id, idempotency_key, request_hash, status, result, created_at)"
    " VALUES (%s, %s, %s, '', 200, '{}', %s)"
)


@pytest.fixture
def conn(seeded_database):
    with connect(seeded_database, "app") as conn:
        conn.execute("SELECT set_config('app.user_id', %s, false)", [str(USER_A)])
        yield conn


def request(value):
    return [USER_A, row_id(USER_A, "api_key"), value, AT]


def test_app_cannot_update_a_row(conn):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("UPDATE api_request SET status = 409")


def test_app_sees_only_its_users_rows(conn):
    assert conn.execute("SELECT DISTINCT user_id FROM api_request").fetchall() == [(USER_A,)]
    assert conn.execute("DELETE FROM api_request WHERE user_id = %s", [USER_B]).rowcount == 0


def test_a_value_of_144_characters_is_the_longest(conn):
    assert conn.execute(INSERT, request("x" * 144)).rowcount == 1
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(INSERT, request("x" * 145))


def test_ticker_cannot_read_it(seeded_database):
    with connect(seeded_database, "ticker") as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("SELECT count(*) FROM api_request")


def test_row_security_is_complete(database):
    with psycopg.connect(database) as conn:
        assert check_row_security(conn) == []
