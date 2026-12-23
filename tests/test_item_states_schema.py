"""The state functions, called as `app` (spec-items.md section 4)."""

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import psycopg
import pytest

from conftest import USER_A, USER_B, connect
from seed import AT, row_id

ITEM, OTHER = row_id(USER_A, "item"), row_id(USER_A, "other item")
SEEDED = row_id(USER_A, "completion")  # of ITEM, not undone, key 'test'
LATER = AT + timedelta(days=1)
DAY = date(2026, 1, 2)


def app_as(database, user_id):
    conn = connect(database, "app")
    if user_id:
        conn.execute("SELECT set_config('app.user_id', %s, false)", [str(user_id)])
    return conn


@pytest.fixture
def app(seeded_database):
    with app_as(seeded_database, USER_A) as conn:
        yield conn


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        yield conn


def complete(conn, item_id=ITEM, key="k1", completion_id=None):
    params = [item_id, completion_id or uuid.uuid4(), key, DAY, LATER]
    return conn.execute("SELECT complete_item(%s, %s, %s, %s, %s, NULL)", params).fetchone()[0]


def drop(conn, item_id=ITEM):
    return conn.execute("SELECT drop_item(%s, %s)", [item_id, LATER]).fetchone()[0]


def reopen(conn, item_id=ITEM, completion_id=None):
    return conn.execute("SELECT reopen_item(%s, %s, %s)", [item_id, completion_id, LATER]).fetchone()[0]


def item(admin, item_id=ITEM):
    query = "SELECT state, closed_at, updated_at FROM item WHERE user_id = %s AND id = %s"
    return admin.execute(query, [USER_A, item_id]).fetchone()


def completions(admin):
    """(item, id, undone_at) of user A's, the seeded one left out."""
    query = "SELECT item_id, id, undone_at FROM completion WHERE user_id = %s AND id <> %s ORDER BY id"
    return admin.execute(query, [USER_A, SEEDED]).fetchall()


def everything(admin):
    return [
        admin.execute(f"SELECT * FROM {table} ORDER BY user_id, id").fetchall() for table in ("item", "completion")
    ]


@pytest.mark.parametrize("user_id", [USER_B, None], ids=["another user", "no user"])
def test_an_item_it_cannot_see_is_not_changed(seeded_database, app, admin, user_id):
    assert drop(app, OTHER)
    before = everything(admin)

    with app_as(seeded_database, user_id) as conn:
        assert complete(conn) is None
        assert complete(conn, key="test") is None
        assert drop(conn) is False
        assert reopen(conn, completion_id=SEEDED) is False
        assert reopen(conn, OTHER) is False

    assert everything(admin) == before


def test_done_writes_one_completion(app, admin):
    completion_id = uuid.uuid4()

    assert complete(app, completion_id=completion_id) == completion_id

    assert item(admin) == ("done", LATER, LATER)
    assert completions(admin) == [(ITEM, completion_id, None)]


def test_undo_opens_the_item_and_keeps_the_completion(app, admin):
    completion_id = complete(app)

    assert reopen(app, completion_id=completion_id) is True

    assert item(admin) == ("open", None, LATER)
    assert completions(admin) == [(ITEM, completion_id, LATER)]


def test_the_same_key_twice_is_one_completion(app, admin):
    first = complete(app)

    assert complete(app) == first
    assert completions(admin) == [(ITEM, first, None)]


def test_the_same_key_from_two_connections_at_once_is_one_completion(seeded_database, app, admin):
    waiting = "SELECT count(*) FROM pg_locks WHERE NOT granted"
    with app_as(seeded_database, USER_A) as second:
        with ThreadPoolExecutor() as pool:
            with app.transaction():
                first = complete(app)
                other = pool.submit(complete, second)
                deadline = time.monotonic() + 10
                while not admin.execute(waiting).fetchone()[0]:
                    assert time.monotonic() < deadline and not other.done(), "the second did not wait"
                    time.sleep(0.01)
            assert other.result(timeout=10) == first

    assert completions(admin) == [(ITEM, first, None)]


@pytest.mark.parametrize("closed", [False, True], ids=["open", "closed"])
def test_a_key_of_another_item_raises(app, admin, closed):
    if closed:
        assert drop(app, OTHER)
    before = everything(admin)

    with pytest.raises(psycopg.errors.UniqueViolation):
        complete(app, OTHER, key="test")

    assert everything(admin) == before


def test_a_second_key_on_a_done_item_writes_nothing(app, admin):
    first = complete(app)

    assert complete(app, key="k2") is None
    assert completions(admin) == [(ITEM, first, None)]


def test_a_dropped_item_cannot_be_completed(app, admin):
    assert drop(app) is True

    assert complete(app) is None
    assert item(admin) == ("dropped", LATER, LATER)
    assert completions(admin) == []


def test_drop_then_reopen(app, admin):
    assert drop(app) is True
    assert drop(app) is False

    assert reopen(app) is True
    assert item(admin) == ("open", None, LATER)
    assert reopen(app) is False


def test_a_done_item_is_not_dropped_or_reopened_without_its_completion(app, admin):
    complete(app)

    assert drop(app) is False
    assert reopen(app) is False
    assert item(admin) == ("done", LATER, LATER)


def test_reopen_with_a_completion_of_another_item_changes_nothing(app, admin):
    complete(app, OTHER)
    before = everything(admin)

    assert reopen(app, OTHER, completion_id=SEEDED) is False

    assert everything(admin) == before


def test_a_second_undo_changes_nothing(app, admin):
    completion_id = complete(app)
    assert reopen(app, completion_id=completion_id)
    complete(app, key="k2")
    before = everything(admin)

    assert reopen(app, completion_id=completion_id) is False

    assert everything(admin) == before


def test_undo_on_an_open_item_marks_the_completion_only(app, admin):
    """A repeating item stays open when done."""
    before = item(admin)

    assert reopen(app, completion_id=SEEDED) is True

    assert item(admin) == before
    query = "SELECT undone_at FROM completion WHERE user_id = %s AND id = %s"
    assert admin.execute(query, [USER_A, SEEDED]).fetchone()[0] == LATER


def test_the_functions_belong_to_owner(database):
    with psycopg.connect(database) as conn:
        query = (
            "SELECT proname, pg_get_userbyid(proowner), prosecdef FROM pg_proc"
            " WHERE proname IN ('complete_item', 'drop_item', 'reopen_item') ORDER BY proname"
        )
        assert conn.execute(query).fetchall() == [
            (name, "owner", True) for name in ("complete_item", "drop_item", "reopen_item")
        ]
