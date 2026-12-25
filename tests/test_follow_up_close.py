"""Done, drop and undo move the next reminder (spec-follow-up.md sections 3, 6 and 9)."""

import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from time import monotonic, sleep
from zoneinfo import ZoneInfo

import psycopg
import pytest

from brain import availability, follow_up, follow_up_store, items, ledger, states
from brain.db.session import as_user
from conftest import USER_A, connect
from seed import SEEDS

LIMA = ZoneInfo("America/Lima")
# Monday 2 March 2026.
MON, TUE = date(2026, 3, 2), date(2026, 3, 3)


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), LIMA)


NOW, LATER, LAST = at(MON, 10), at(MON, 11), at(MON, 12)
FIRST_REMINDER = at(TUE, 18)


@pytest.fixture(autouse=True)
def no_holidays(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(follow_up_store, "_holidays", lambda: {})


@pytest.fixture
def database(fresh_database: str) -> str:
    with psycopg.connect(fresh_database) as admin:
        SEEDS["app_user"](admin, USER_A)
    with connect(fresh_database, "app") as conn, as_user(conn, USER_A):
        availability.seed_week_in(conn, USER_A, NOW)
    return fresh_database


@pytest.fixture
def conn(database: str) -> Iterator[psycopg.Connection]:
    with connect(database, "app") as conn:
        yield conn


def create(conn: psycopg.Connection) -> uuid.UUID:
    return items.create(conn, USER_A, NOW, "x", dates={"on": items.Day(TUE, TUE)}).item_id


def debt(conn: psycopg.Connection) -> uuid.UUID:
    item_id = create(conn)
    ledger.set_money(conn, USER_A, item_id, NOW, "owe", "PEN")
    ledger.record(conn, USER_A, item_id, NOW, "principal", 500, f"principal:{item_id}")
    return item_id


def run(database: str, query: str, params: list) -> list[tuple]:
    with psycopg.connect(database) as admin:
        cursor = admin.execute(query, params)
        return cursor.fetchall() if cursor.description else []


def stored(database: str, item_id: uuid.UUID, column: str = "next_fire_at"):
    return run(database, f"SELECT {column} FROM follow_up WHERE item_id = %s", [item_id])[0][0]


def wait_for(database: str, waiter: uuid.UUID, awaited: uuid.UUID) -> None:
    """What setting a wait will write, until there is an operation for it."""
    query = "UPDATE follow_up SET waits_for_item_id = %s, waits_since = %s, next_fire_at = NULL WHERE item_id = %s"
    run(database, query, [awaited, NOW, waiter])


def test_done_empties_the_next_instant_and_undo_restores_it(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn)
    run(database, "UPDATE follow_up SET snooze_count = 2 WHERE item_id = %s", [item_id])

    done = states.done(conn, USER_A, item_id, "k1", LATER)

    assert stored(database, item_id) is None
    assert stored(database, item_id, "last_response_at") == LATER
    assert stored(database, item_id, "snooze_count") == 0

    states.undo_done(conn, USER_A, item_id, done.completion_id, LAST)

    assert stored(database, item_id) == FIRST_REMINDER


def test_n10_the_same_done_tap_twice_changes_nothing_more(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn)
    states.done(conn, USER_A, item_id, "k1", LATER)

    assert states.done(conn, USER_A, item_id, "k1", LAST).new is False
    assert stored(database, item_id, "last_response_at") == LATER


def test_drop_empties_the_next_instant_and_undo_restores_it(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn)

    states.drop(conn, USER_A, item_id, LATER)

    assert stored(database, item_id) is None
    assert stored(database, item_id, "last_response_at") == LATER

    states.undo_drop(conn, USER_A, item_id, LAST)

    assert stored(database, item_id) == FIRST_REMINDER


def test_a_paid_debt_stops_and_a_reversal_restarts_it(conn: psycopg.Connection, database: str) -> None:
    item_id = debt(conn)

    paid = ledger.record(conn, USER_A, item_id, LATER, "repayment", 500, "pay")

    assert stored(database, item_id) is None

    ledger.reverse(conn, USER_A, paid.entry_id, LAST, "back")

    assert stored(database, item_id) == FIRST_REMINDER


def test_n12_a_waiting_item_reminds_after_the_other_and_not_once_undone(
    conn: psycopg.Connection, database: str
) -> None:
    awaited, waiter = create(conn), create(conn)
    wait_for(database, waiter, awaited)

    done = states.done(conn, USER_A, awaited, "k1", LATER)

    assert stored(database, waiter) == FIRST_REMINDER

    states.undo_done(conn, USER_A, awaited, done.completion_id, LAST)

    assert stored(database, waiter) is None


def test_dropping_the_awaited_item_frees_the_waiter_and_says_so(conn: psycopg.Connection, database: str) -> None:
    awaited, waiter = create(conn), create(conn)
    wait_for(database, waiter, awaited)

    dropped = states.drop(conn, USER_A, awaited, LATER)

    assert dropped == states.Dropped((waiter,))
    assert stored(database, waiter, "waits_for_item_id") is None
    assert stored(database, waiter) == FIRST_REMINDER


def test_the_ledgers_drop_reports_the_freed_items(conn: psycopg.Connection, database: str) -> None:
    awaited, waiter = create(conn), create(conn)
    wait_for(database, waiter, awaited)

    dropped = ledger.drop(conn, USER_A, awaited, "k1", LATER)

    assert dropped == ledger.Dropped("dropped", None, (waiter,))


def test_done_with_the_rest_paid_stops_and_its_undo_restarts(conn: psycopg.Connection, database: str) -> None:
    item_id = debt(conn)
    run(database, "UPDATE follow_up SET snooze_count = 2 WHERE item_id = %s", [item_id])

    done = ledger.done(conn, USER_A, item_id, "k1", LATER, rest="paid")

    assert stored(database, item_id) is None
    assert stored(database, item_id, "last_response_at") == LATER
    assert stored(database, item_id, "snooze_count") == 0

    ledger.undo_done(conn, USER_A, item_id, done.completion_id, LAST)

    assert stored(database, item_id) == FIRST_REMINDER
    assert stored(database, item_id, "last_response_at") == LAST


def test_a_forgiving_drop_that_closes_frees_the_waiter(conn: psycopg.Connection, database: str) -> None:
    awaited, waiter = debt(conn), create(conn)
    wait_for(database, waiter, awaited)

    dropped = ledger.drop(conn, USER_A, awaited, "k1", LATER, balance="forgive")

    assert dropped.state == "done"
    assert stored(database, awaited) is None
    assert stored(database, waiter) == FIRST_REMINDER


def test_a_wait_set_while_the_item_is_dropped_does_not_stay(conn: psycopg.Connection, database: str) -> None:
    awaited, waiter = create(conn), create(conn)
    with connect(database, "app") as other, ThreadPoolExecutor(max_workers=1) as pool:
        with as_user(conn, USER_A):
            follow_up_store.lock_waits(conn, USER_A)
            dropping = pool.submit(ledger.drop, other, USER_A, awaited, "k1", LATER)
            until_blocked(database, dropping)
            query = "UPDATE follow_up SET waits_for_item_id = %s, waits_since = %s WHERE item_id = %s"
            conn.execute(query, [awaited, NOW, waiter])
        assert dropping.result(timeout=30).released == (waiter,)

    assert stored(database, waiter, "waits_for_item_id") is None


def until_blocked(database: str, running) -> None:
    deadline = monotonic() + timedelta(seconds=30).total_seconds()
    query = "SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
    while not run(database, query, []):
        assert not running.done() and monotonic() < deadline, "the drop did not wait for the lock"
        sleep(0.05)


def test_an_edit_of_a_waiter_does_not_deadlock_with_done_on_the_awaited_item(
    conn: psycopg.Connection, database: str
) -> None:
    awaited, waiter = create(conn), create(conn)
    follow_up.set_wait(conn, USER_A, waiter, NOW, awaited)

    with connect(database, "app") as other, ThreadPoolExecutor(max_workers=1) as pool:
        with as_user(conn, USER_A):
            states.lock_item(conn, USER_A, awaited)
            edit = pool.submit(follow_up.set_pace, other, USER_A, waiter, LATER, 2, "day")
            # Long enough to finish, or to block on the awaited item.
            deadline = monotonic() + 3
            while not edit.done() and monotonic() < deadline:
                sleep(0.05)
            states.done_in(conn, USER_A, awaited, "k1", LAST)
        edit.result(timeout=10)

    assert stored(database, waiter, "pace_every") == 2


def test_a_usual_amount_does_not_deadlock_with_an_edit_of_a_waiter(
    conn: psycopg.Connection, database: str
) -> None:
    awaited, waiter = create(conn), create(conn)
    follow_up.set_repeat(conn, USER_A, awaited, NOW, 1, "month")
    ledger.set_money(conn, USER_A, awaited, NOW, "owe", "PEN")
    follow_up.set_wait(conn, USER_A, waiter, NOW, awaited)

    with connect(database, "app") as other, ThreadPoolExecutor(max_workers=1) as pool:
        with as_user(conn, USER_A):
            states.lock_item(conn, USER_A, awaited)
            edit = pool.submit(follow_up.set_pace, other, USER_A, waiter, LATER, 2, "day")
            deadline = monotonic() + 3
            while not edit.done() and monotonic() < deadline:
                sleep(0.05)
            ledger.set_usual_amount_in(conn, USER_A, awaited, LAST, 50)
        edit.result(timeout=10)

    assert stored(database, waiter, "pace_every") == 2
