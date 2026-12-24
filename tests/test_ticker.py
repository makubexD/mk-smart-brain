"""The ticker's pass, connected as `ticker` (spec-follow-up.md section 7)."""

import logging
import uuid
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import psycopg
import pytest

from brain import availability, follow_up, follow_up_store, items, states, ticker
from brain.clock import FixedClock
from brain.db.session import as_user
from conftest import USER_A, USER_B, connect
from seed import SEEDS

LIMA = ZoneInfo("America/Lima")


def at(number: int, hour: int, minute: int = 0) -> datetime:
    """A day of March 2026; the 2nd is a Monday."""
    return datetime.combine(date(2026, 3, number), time(hour, minute), LIMA)


NOW = at(2, 10)
TUE = date(2026, 3, 3)


@pytest.fixture(autouse=True)
def no_holidays(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(follow_up_store, "_holidays", lambda: {})


@pytest.fixture
def database(fresh_database: str) -> str:
    with psycopg.connect(fresh_database) as admin:
        SEEDS["app_user"](admin, USER_A)
        SEEDS["app_user"](admin, USER_B)
    with connect(fresh_database, "app") as conn:
        for user_id in (USER_A, USER_B):
            with as_user(conn, user_id):
                availability.seed_week_in(conn, user_id, NOW)
    return fresh_database


@pytest.fixture
def conn(database: str) -> Iterator[psycopg.Connection]:
    with connect(database, "app") as conn:
        yield conn


@pytest.fixture
def ticking(database: str) -> Iterator[psycopg.Connection]:
    with connect(database, "ticker") as conn:
        yield conn


def create(
    conn: psycopg.Connection, user_id: uuid.UUID = USER_A, on: items.Day | items.At | None = None
) -> uuid.UUID:
    dates = {"on": on or items.Day(TUE, TUE)}
    return items.create(conn, user_id, NOW, "secret title", dates=dates).item_id


def tick(ticking: psycopg.Connection, instant: datetime) -> int:
    return ticker.tick(ticking, FixedClock(instant), {})


def run(database: str, query: str, params: list | None = None) -> list[tuple]:
    with psycopg.connect(database) as admin:
        cursor = admin.execute(query, params)
        return cursor.fetchall() if cursor.description else []


def attempts(database: str, item_id: uuid.UUID) -> list[tuple]:
    """(scheduled_for, kind, skipped) in the order they fired."""
    query = (
        "SELECT a.scheduled_for, a.kind, a.skipped FROM follow_up_attempt AS a JOIN follow_up AS f"
        " ON f.id = a.follow_up_id WHERE f.item_id = %s ORDER BY a.fired_at"
    )
    return run(database, query, [item_id])


def next_fire_at(database: str, item_id: uuid.UUID) -> datetime | None:
    return run(database, "SELECT next_fire_at FROM follow_up WHERE item_id = %s", [item_id])[0][0]


def deliver(database: str, instant: datetime) -> None:
    run(database, "UPDATE outbox SET status = 'sent', delivered_at = %s WHERE delivered_at IS NULL", [instant])


def test_n18_a_due_row_gets_an_attempt_an_outbox_row_and_its_next_instant(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn)
    assert next_fire_at(database, item_id) == at(3, 18)

    assert tick(ticking, at(3, 18)) == 1

    assert attempts(database, item_id) == [(at(3, 18), "reminder", 0)]
    query = "SELECT user_id, item_id, kind, scheduled_for, status FROM outbox"
    assert run(database, query) == [(USER_A, item_id, "reminder", at(3, 18), "pending")]
    assert next_fire_at(database, item_id) == at(4, 18)


def test_n1_a_free_item_fires_at_18_once(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    create(conn)

    assert [tick(ticking, at(3, 17, 59)), tick(ticking, at(3, 18)), tick(ticking, at(3, 18, 30))] == [0, 1, 0]


def test_n2_an_hourly_item_is_silent_in_sleep_and_gets_one_message_after_it(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn)
    availability.set_moment(conn, USER_A, NOW, item_id, "any")
    follow_up.set_pace(conn, USER_A, item_id, NOW, 1, "hour")
    follow_up.set_on_ignore(conn, USER_A, item_id, NOW, "never")
    assert tick(ticking, at(3, 21)) == 1

    assert [tick(ticking, at(3, 23)), tick(ticking, at(4, 3))] == [0, 0]
    assert [tick(ticking, at(4, 9)), tick(ticking, at(4, 9, 10))] == [1, 0]

    assert len(attempts(database, item_id)) == 2


def test_n3_a_clock_time_fires_at_that_time(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn, on=items.At(at(3, 7)))

    assert [tick(ticking, at(3, 6, 59)), tick(ticking, at(3, 7))] == [0, 1]

    assert attempts(database, item_id) == [(at(3, 7), "reminder", 0)]


def test_a_week_asleep_gives_one_message_that_counts_the_skipped(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn)

    assert [tick(ticking, at(10, 19)), tick(ticking, at(10, 19, 1))] == [1, 0]

    ((scheduled_for, kind, skipped),) = attempts(database, item_id)
    assert (scheduled_for, kind) == (at(3, 18), "reminder")
    assert skipped == 7
    assert next_fire_at(database, item_id) > at(10, 19)


def test_a_done_row_writes_nothing(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn)
    states.done(conn, USER_A, item_id, "done", NOW)
    run(database, "UPDATE follow_up SET next_fire_at = %s", [at(3, 18)])

    assert tick(ticking, at(3, 18)) == 0

    assert attempts(database, item_id) == []
    assert next_fire_at(database, item_id) is None


def test_a_row_that_is_not_allowed_now_only_moves(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn)
    run(database, "UPDATE follow_up SET next_fire_at = %s", [at(3, 18)])

    assert tick(ticking, at(3, 23)) == 0

    assert attempts(database, item_id) == []
    assert next_fire_at(database, item_id) == at(4, 18)


def test_n16_each_user_gets_their_own_rows(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    first, second = create(conn), create(conn, USER_B)

    assert tick(ticking, at(3, 18)) == 2

    query = "SELECT user_id, item_id FROM outbox ORDER BY user_id"
    assert run(database, query) == [(USER_A, first), (USER_B, second)]
    query = "SELECT DISTINCT user_id FROM follow_up_attempt ORDER BY user_id"
    assert run(database, query) == [(USER_A,), (USER_B,)]


def test_a_user_whose_data_fails_does_not_stop_the_other(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str, caplog: pytest.LogCaptureFixture
) -> None:
    first, second = create(conn), create(conn, USER_B)
    run(database, "UPDATE app_user SET timezone = 'Nowhere/City' WHERE id = %s", [USER_A])

    with caplog.at_level(logging.ERROR):
        assert tick(ticking, at(3, 18)) == 1

    assert attempts(database, first) == []
    assert len(attempts(database, second)) == 1
    assert str(USER_A) in caplog.text
    assert "Nowhere" not in caplog.text


def test_one_bad_item_does_not_stop_the_others(
    conn: psycopg.Connection,
    ticking: psycopg.Connection,
    database: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    good, bad = create(conn), create(conn)
    facts_in = follow_up_store.facts_in

    def failing(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> object:
        if item_id == bad:
            # A failed statement, so that only a savepoint keeps the transaction usable.
            conn.execute("SELECT 'secret title'::integer")
        return facts_in(conn, user_id, item_id)

    monkeypatch.setattr(follow_up_store, "facts_in", failing)

    with caplog.at_level(logging.ERROR):
        assert tick(ticking, at(3, 18)) == 1

    assert len(attempts(database, good)) == 1
    assert attempts(database, bad) == []
    assert str(bad) in caplog.text
    assert "secret" not in caplog.text


def ignore_until_the_question(ticking: psycopg.Connection, database: str) -> None:
    """Deliver each evening's reminder from Tuesday 3 to Monday 9: seven ignored days."""
    for number in range(3, 10):
        assert tick(ticking, at(number, 20)) == 1
        deliver(database, at(number, 20))


def test_a_delivered_question_is_not_asked_again_for_seven_days(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn)
    ignore_until_the_question(ticking, database)
    assert tick(ticking, at(10, 20)) == 1
    deliver(database, at(10, 20))

    assert [tick(ticking, at(number, 20)) for number in range(11, 18)] == [0, 0, 0, 0, 0, 0, 1]

    kinds = [kind for _, kind, _ in attempts(database, item_id)]
    assert kinds == ["reminder"] * 7 + ["ask", "ask"]


def test_a_question_that_was_not_delivered_is_tried_again(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn)
    ignore_until_the_question(ticking, database)

    assert [tick(ticking, at(10, 20)), tick(ticking, at(11, 20))] == [1, 1]

    assert [kind for _, kind, _ in attempts(database, item_id)][-2:] == ["ask", "ask"]


def test_n20_an_escalating_item_fires_at_lunch_on_the_third_day(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn)
    follow_up.set_on_ignore(conn, USER_A, item_id, NOW, "escalate")
    for number in (3, 4):
        assert tick(ticking, at(number, 18)) == 1
        deliver(database, at(number, 18))

    assert next_fire_at(database, item_id) == at(5, 13)
    assert tick(ticking, at(5, 13)) == 1


def test_an_item_snoozed_an_hour_gets_exactly_one_attempt_after_it(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn)
    follow_up.snooze(conn, USER_A, item_id, at(3, 19), "hour", 0)

    assert [tick(ticking, at(3, 19, 30)), tick(ticking, at(3, 20)), tick(ticking, at(3, 20, 5))] == [0, 1, 0]

    assert attempts(database, item_id) == [(at(3, 20), "reminder", 0)]


def test_an_instant_already_attempted_is_not_queued_and_the_row_moves_on(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn)
    query = (
        "INSERT INTO follow_up_attempt (id, user_id, follow_up_id, scheduled_for, kind, fired_at)"
        " SELECT %s, user_id, id, %s, 'reminder', %s FROM follow_up WHERE item_id = %s"
    )
    run(database, query, [uuid.uuid4(), at(3, 18), NOW - timedelta(days=1), item_id])

    assert tick(ticking, at(3, 18)) == 0

    assert run(database, "SELECT count(*) FROM outbox") == [(0,)]
    assert next_fire_at(database, item_id) == at(4, 18)

    follow_up.recompute(conn, USER_A, NOW)

    assert next_fire_at(database, item_id) == at(4, 18)
