"""Done, drop, undo and notes (spec-items.md section 4)."""

from datetime import UTC, date, datetime

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from brain import accounts, states
from brain.db.session import as_user, connect
from brain.errors import NotFound
from conftest import PASSWORDS, USER_A, USER_B
from seed import row_id

ITEM, OTHER = row_id(USER_A, "item"), row_id(USER_A, "other item")
THEIRS, THEIR_COMPLETION = row_id(USER_B, "item"), row_id(USER_B, "completion")
# 23:30 on 1 March in Lima, already 2 March in UTC.
AT = datetime(2026, 3, 2, 4, 30, tzinfo=UTC)


@pytest.fixture
def conn(seeded_database):
    with connect(make_conninfo(seeded_database, user="app", password=PASSWORDS["app"])) as conn:
        yield conn


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        yield conn


def state(admin, item_id=ITEM):
    return admin.execute("SELECT state FROM item WHERE id = %s", [item_id]).fetchone()[0]


def completion(admin, completion_id, columns="item_id, done_on, undone_at, note"):
    return admin.execute(f"SELECT {columns} FROM completion WHERE id = %s", [completion_id]).fetchone()


def everything(admin):
    return [admin.execute(f"SELECT * FROM {t} ORDER BY user_id, id").fetchall() for t in ("item", "completion")]


def test_done_then_undone(conn, admin):
    done = states.done(conn, USER_A, ITEM, "k1", AT)

    assert done.new is True
    assert state(admin) == "done"
    assert completion(admin, done.completion_id) == (ITEM, date(2026, 3, 1), None, None)

    assert states.undo_done(conn, USER_A, ITEM, done.completion_id, AT) is True

    assert state(admin) == "open"
    assert completion(admin, done.completion_id, "undone_at") == (AT,)
    assert states.undo_done(conn, USER_A, ITEM, done.completion_id, AT) is False


def test_the_same_tap_twice_is_one_completion(conn, admin):
    first = states.done(conn, USER_A, ITEM, "k1", AT)

    second = states.done(conn, USER_A, ITEM, "k1", AT)

    assert second == states.Done(first.completion_id, False)


def test_an_item_that_is_not_open_is_not_done(conn, admin):
    assert states.drop(conn, USER_A, ITEM, AT) == states.Dropped(())
    assert states.drop(conn, USER_A, ITEM, AT) is None

    assert states.done(conn, USER_A, ITEM, "k1", AT) is None
    assert state(admin) == "dropped"

    assert states.undo_drop(conn, USER_A, ITEM, AT) is True
    assert state(admin) == "open"
    assert states.undo_drop(conn, USER_A, ITEM, AT) is False


def test_a_key_of_another_item_is_refused_and_the_transaction_goes_on(conn, admin):
    with as_user(conn, USER_A):
        with pytest.raises(ValueError):
            states.done_in(conn, USER_A, OTHER, "test", AT)
        states.drop_in(conn, USER_A, OTHER, AT)

    assert state(admin, OTHER) == "dropped"


def test_the_day_is_the_users_not_utcs(conn, admin):
    accounts.set_timezone(conn, USER_A, "Europe/Madrid", AT)

    done = states.done(conn, USER_A, ITEM, "k1", AT)

    assert completion(admin, done.completion_id, "done_on") == (date(2026, 3, 2),)


def test_a_past_day_is_kept(conn, admin):
    done = states.done(conn, USER_A, ITEM, "k1", AT, done_on=date(2026, 2, 20))

    assert completion(admin, done.completion_id, "done_on") == (date(2026, 2, 20),)


@pytest.mark.parametrize(
    "key, at, done_on",
    [
        ("k1", AT, date(2026, 3, 2)),  # tomorrow in Lima
        ("k1", AT, AT),
        ("k1", datetime(2026, 3, 2), None),
        ("", AT, None),
    ],
    ids=["future day", "instant as day", "naive instant", "blank key"],
)
def test_a_done_that_cannot_be_is_refused(conn, admin, key, at, done_on):
    before = everything(admin)

    with pytest.raises(ValueError):
        states.done(conn, USER_A, ITEM, key, at, done_on=done_on)

    assert everything(admin) == before


def test_a_note_is_added_corrected_and_cleared(conn, admin):
    done = states.done(conn, USER_A, ITEM, "k1", AT)

    for text, stored in ((" pagado ", "pagado"), ("pagado en el banco", "pagado en el banco"), ("  ", None)):
        states.set_note(conn, USER_A, done.completion_id, text)
        assert completion(admin, done.completion_id, "note") == (stored,)


@pytest.mark.parametrize(
    "change",
    [
        lambda conn: states.done(conn, USER_A, THEIRS, "k1", AT),
        lambda conn: states.drop(conn, USER_A, THEIRS, AT),
        lambda conn: states.undo_drop(conn, USER_A, THEIRS, AT),
        lambda conn: states.undo_done(conn, USER_A, THEIRS, THEIR_COMPLETION, AT),
        lambda conn: states.undo_done(conn, USER_A, ITEM, THEIR_COMPLETION, AT),
        lambda conn: states.undo_done(conn, USER_A, OTHER, row_id(USER_A, "completion"), AT),
        lambda conn: states.set_note(conn, USER_A, THEIR_COMPLETION, "x"),
    ],
    ids=["done", "drop", "undo drop", "undo done", "their completion", "another item's completion", "note"],
)
def test_what_is_not_the_users_is_not_found(conn, admin, change):
    before = everything(admin)

    with pytest.raises(NotFound):
        change(conn)

    assert everything(admin) == before
