"""What another module's transaction does to the outbox (spec-delivery.md sections 2 and 3)."""

import uuid
from datetime import date, timedelta
from itertools import count

import psycopg
import pytest

from brain import outbox_store
from brain.db.session import as_user
from conftest import connect
from seed import AT, row_id, seed

LATER = AT + timedelta(hours=1)
_days = count()


@pytest.fixture
def admin(database):
    with psycopg.connect(database, autocommit=True) as conn:
        yield conn


@pytest.fixture
def app(database):
    with connect(database, "app") as conn:
        yield conn


@pytest.fixture
def user(admin):
    user_id = uuid.uuid4()
    seed(admin, user_id)
    return user_id


def queue(admin, user_id, item, status="pending", delivered_at=None):
    """An outbox row of the user's item. A check of a day of its own is its source."""
    check, row = uuid.uuid4(), uuid.uuid4()
    day = date(2030, 1, 1) + timedelta(days=next(_days))
    admin.execute("INSERT INTO daily_check (id, user_id, day) VALUES (%s, %s, %s)", [check, user_id, day])
    admin.execute(
        "INSERT INTO outbox (id, user_id, daily_check_id, item_id, kind, scheduled_for, status, delivered_at)"
        " VALUES (%s, %s, %s, %s, 'reminder', %s, %s, %s)",
        [row, user_id, check, item and row_id(user_id, item), AT, status, delivered_at],
    )
    return row


def stored(admin, rows, column):
    query = f"SELECT id, {column} FROM outbox WHERE id = ANY(%s)"
    values = dict(admin.execute(query, [list(rows)]).fetchall())
    return [values[row] for row in rows]


def void(app, user_id, *items):
    with as_user(app, user_id):
        outbox_store.void_pending(app, user_id, items)


def mark(app, user_id, *items, at=LATER):
    with as_user(app, user_id):
        outbox_store.mark_stale(app, user_id, items, at)


def test_voiding_sets_only_pending_rows_of_those_items_and_that_user(admin, app, user):
    other_user = uuid.uuid4()
    seed(admin, other_user)
    mine = [queue(admin, user, "item"), queue(admin, user, "item")]
    kept = [
        queue(admin, user, "item", "sent"),
        queue(admin, user, "item", "failed"),
        queue(admin, user, "item", "merged"),
        queue(admin, user, "other item"),
        queue(admin, user, None),
        queue(admin, other_user, "item"),
    ]

    void(app, user, row_id(user, "item"), row_id(other_user, "item"))

    assert stored(admin, mine, "status") == ["void", "void"]
    assert stored(admin, kept, "status") == ["sent", "failed", "merged", "pending", "pending", "pending"]


def test_voiding_again_changes_nothing(admin, app, user):
    rows = [queue(admin, user, "item")]
    void(app, user, row_id(user, "item"))
    before = stored(admin, rows, "xmin::text")

    void(app, user, row_id(user, "item"))

    assert stored(admin, rows, "xmin::text") == before


def test_only_the_latest_sent_row_of_each_item_is_marked(admin, app, user):
    latest = [
        queue(admin, user, "item", "sent", AT + timedelta(minutes=2)),
        queue(admin, user, "other item", "sent", AT),
    ]
    others = [
        queue(admin, user, "item", "sent", AT + timedelta(minutes=1)),
        queue(admin, user, "item", "merged", AT + timedelta(minutes=3)),
        queue(admin, user, "item"),
    ]

    mark(app, user, row_id(user, "item"), row_id(user, "other item"))

    assert stored(admin, latest, "stale_at") == [LATER, LATER]
    assert stored(admin, others, "stale_at") == [None, None, None]


def test_an_item_with_no_sent_row_has_nothing_marked(admin, app, user):
    rows = [queue(admin, user, "other item"), queue(admin, user, "other item", "void")]

    mark(app, user, row_id(user, "other item"))

    assert stored(admin, rows, "stale_at") == [None, None]


def test_marking_leaves_other_users_rows(admin, app, user):
    other_user = uuid.uuid4()
    seed(admin, other_user)
    rows = [queue(admin, other_user, "item", "sent", AT)]

    mark(app, user, row_id(other_user, "item"))

    assert stored(admin, rows, "stale_at") == [None]


@pytest.mark.parametrize("call", [void, mark])
def test_each_needs_the_transaction_of_that_user(app, user, call):
    with as_user(app, uuid.uuid4()), pytest.raises(RuntimeError, match="as_user"):
        if call is void:
            outbox_store.void_pending(app, user, [])
        else:
            outbox_store.mark_stale(app, user, [], AT)


def test_ticker_cannot_update_the_outbox(database, user):
    with connect(database, "ticker") as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE outbox SET stale_at = %s WHERE user_id = %s", [AT, user])
