from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

import brain
from brain.db.session import as_user, connect
from conftest import PASSWORDS, USER_A


@pytest.fixture
def conn(seeded_database):
    with connect(make_conninfo(seeded_database, user="app", password=PASSWORDS["app"])) as conn:
        yield conn


def visible(conn):
    return conn.execute("SELECT count(*) FROM app_user").fetchone()[0]


def test_the_connection_is_autocommit_and_read_committed(conn):
    assert conn.autocommit
    assert conn.isolation_level == psycopg.IsolationLevel.READ_COMMITTED


def test_the_user_is_set_for_the_block_only(conn):
    with as_user(conn, USER_A):
        assert visible(conn) == 1
    assert visible(conn) == 0


def test_the_user_is_cleared_after_an_exception(conn):
    with pytest.raises(RuntimeError), as_user(conn, USER_A):
        raise RuntimeError

    assert visible(conn) == 0


def test_nested_use_is_refused(conn):
    with as_user(conn, USER_A), pytest.raises(RuntimeError, match="transaction"):
        with as_user(conn, USER_A):
            pass


def test_a_connection_in_a_transaction_is_refused(conn):
    with conn.transaction(), pytest.raises(RuntimeError, match="transaction"):
        with as_user(conn, USER_A):
            pass


def test_only_the_session_module_names_the_setting():
    package = Path(brain.__file__).parent
    naming = [
        path.relative_to(package).as_posix()
        for path in package.rglob("*.py")
        if "app.user_id" in path.read_text(encoding="utf-8")
    ]

    assert naming == ["db/session.py"]
