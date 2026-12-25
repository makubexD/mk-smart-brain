"""The morning check: what was reminded yesterday and is still open (spec-follow-up.md section 6)."""

import uuid
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import psycopg
import pytest

from brain import availability, follow_up, follow_up_store, items, ledger, settings, states, ticker
from brain.clock import FixedClock
from brain.db.session import as_user
from conftest import USER_A, USER_B, connect
from seed import SEEDS

LIMA = ZoneInfo("America/Lima")


def at(number: int, hour: int, minute: int = 0) -> datetime:
    """A day of March 2026; the 2nd is a Monday. The preset week sleeps from 22:00 to 09:00."""
    return datetime.combine(date(2026, 3, number), time(hour, minute), LIMA)


NOW = at(2, 10)
# The day the reminders are delivered, and the morning after.
YESTERDAY, TODAY = date(2026, 3, 3), date(2026, 3, 4)
DELIVERED, WAKE, NOON = at(3, 18), at(4, 9), at(4, 12)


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


def create(conn: psycopg.Connection, user_id: uuid.UUID = USER_A) -> uuid.UUID:
    dates = {"on": items.Day(YESTERDAY, YESTERDAY)}
    return items.create(conn, user_id, NOW, "secret title", dates=dates).item_id


def tick(ticking: psycopg.Connection, instant: datetime) -> int:
    return ticker.tick(ticking, FixedClock(instant), {})


def run(database: str, query: str, params: list | None = None) -> list[tuple]:
    with psycopg.connect(database) as admin:
        cursor = admin.execute(query, params)
        return cursor.fetchall() if cursor.description else []


def deliver(database: str, instant: datetime) -> None:
    run(database, "UPDATE outbox SET status = 'sent', delivered_at = %s WHERE delivered_at IS NULL", [instant])


def remind(ticking: psycopg.Connection, database: str) -> None:
    """Fire and deliver what is due yesterday evening."""
    assert tick(ticking, DELIVERED) >= 1
    deliver(database, DELIVERED)


def stop_reminding(database: str) -> None:
    """So that the next pass can only queue a check."""
    run(database, "UPDATE follow_up SET next_fire_at = NULL")


def checks(database: str) -> list[tuple]:
    """(user_id, day, item_id, scheduled_for) of every check queued."""
    return run(
        database,
        "SELECT d.user_id, d.day, o.item_id, o.scheduled_for FROM daily_check AS d"
        " LEFT JOIN outbox AS o ON o.daily_check_id = d.id AND o.kind = 'check' ORDER BY d.user_id, d.day",
    )


def test_n17_something_open_from_yesterday_gets_one_check(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn)
    remind(ticking, database)
    stop_reminding(database)

    assert [tick(ticking, at(4, 8, 59)), tick(ticking, WAKE), tick(ticking, at(4, 9, 1))] == [0, 1, 0]

    assert checks(database) == [(USER_A, TODAY, None, WAKE)]
    assert follow_up.yesterday_open(conn, USER_A, WAKE) == (item_id,)


def test_n17_nothing_open_from_yesterday_gets_none(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn)
    remind(ticking, database)
    states.done(conn, USER_A, item_id, "k1", at(3, 20))

    assert tick(ticking, WAKE) == 0

    assert checks(database) == []
    assert follow_up.yesterday_open(conn, USER_A, WAKE) == ()


def test_nothing_delivered_gets_no_check(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    create(conn)
    assert tick(ticking, DELIVERED) == 1
    stop_reminding(database)

    assert tick(ticking, WAKE) == 0


def test_n21_the_tick_closes_yesterday_and_today_stays_open(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn)
    follow_up.set_repeat(conn, USER_A, item_id, NOW, 1, "day")
    remind(ticking, database)
    stop_reminding(database)
    assert tick(ticking, WAKE) == 1

    states.done(conn, USER_A, item_id, "k1", at(4, 9, 30), done_on=YESTERDAY)

    assert run(database, "SELECT done_on, occurrence_on FROM completion") == [(YESTERDAY, YESTERDAY)]
    assert run(database, "SELECT state FROM item") == [("open",)]
    assert run(database, "SELECT first_day FROM item_date WHERE item_id = %s", [item_id]) == [(TODAY,)]
    assert follow_up.yesterday_open(conn, USER_A, WAKE) == ()


def test_an_ask_counts_and_a_turn_message_does_not(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    asked, turned = create(conn), create(conn)
    remind(ticking, database)
    stop_reminding(database)
    run(database, "UPDATE outbox SET kind = 'ask' WHERE item_id = %s", [asked])
    run(database, "UPDATE outbox SET kind = 'turn' WHERE item_id = %s", [turned])

    assert tick(ticking, WAKE) == 1

    assert follow_up.yesterday_open(conn, USER_A, WAKE) == (asked,)


def test_only_turn_messages_get_no_check(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    create(conn)
    remind(ticking, database)
    stop_reminding(database)
    run(database, "UPDATE outbox SET kind = 'turn'")

    assert tick(ticking, WAKE) == 0


def test_the_setting_off_gets_no_check(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    create(conn)
    remind(ticking, database)
    settings.registry.set_value(conn, USER_A, "morning_check", False, at(3, 19))
    stop_reminding(database)

    assert tick(ticking, WAKE) == 0

    assert checks(database) == []


def test_a_restarted_ticker_sends_no_second_check(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    create(conn)
    remind(ticking, database)
    stop_reminding(database)
    assert tick(ticking, WAKE) == 1

    with connect(database, "ticker") as restarted:
        assert tick(restarted, at(4, 10)) == 0

    assert len(checks(database)) == 1


@pytest.mark.parametrize(("instant", "queued"), [(at(4, 11, 59), 1), (NOON, 0)], ids=["inside", "after"])
def test_the_check_goes_only_inside_the_window(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str, instant: datetime, queued: int
) -> None:
    create(conn)
    remind(ticking, database)
    stop_reminding(database)

    assert tick(ticking, instant) == queued


def test_an_undo_at_noon_sends_none(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn)
    remind(ticking, database)
    done = states.done(conn, USER_A, item_id, "k1", at(3, 20))
    assert tick(ticking, WAKE) == 0

    states.undo_done(conn, USER_A, item_id, done.completion_id, NOON)
    stop_reminding(database)

    assert tick(ticking, NOON + timedelta(minutes=1)) == 0
    assert checks(database) == []


def test_a_check_is_no_response_and_no_ignored_day(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    create(conn)
    remind(ticking, database)
    stop_reminding(database)
    query = "SELECT last_response_at FROM follow_up"
    before = run(database, query)

    assert tick(ticking, WAKE) == 1

    assert run(database, query) == before
    assert run(database, "SELECT count(*) FROM follow_up_attempt") == [(1,)]


def test_each_user_gets_only_their_own_check(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    create(conn, USER_B)
    remind(ticking, database)
    stop_reminding(database)

    assert tick(ticking, WAKE) == 1

    assert [user_id for user_id, *_ in checks(database)] == [USER_B]


def test_a_disabled_user_gets_no_check(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    create(conn)
    remind(ticking, database)
    stop_reminding(database)
    run(database, "UPDATE app_user SET status = 'disabled' WHERE id = %s", [USER_A])

    assert tick(ticking, WAKE) == 0


def test_a_week_with_no_sleep_checks_from_9(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    create(conn)
    availability.set_blocks(conn, USER_A, NOW, "sleep", [])
    remind(ticking, database)
    stop_reminding(database)

    assert [tick(ticking, at(4, 8, 59)), tick(ticking, WAKE)] == [0, 1]


def test_a_bill_done_after_midnight_is_not_listed_again(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn)
    follow_up.set_repeat(conn, USER_A, item_id, NOW, 1, "month")
    remind(ticking, database)
    states.done(conn, USER_A, item_id, "k1", at(4, 0, 30))

    assert follow_up.yesterday_open(conn, USER_A, WAKE) == ()
    assert tick(ticking, WAKE) == 0


def test_a_skipped_occurrence_is_not_listed(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    item_id = create(conn)
    follow_up.set_repeat(conn, USER_A, item_id, NOW, 1, "week")
    remind(ticking, database)
    assert follow_up.skip_once(conn, USER_A, item_id, at(3, 20), YESTERDAY)

    assert follow_up.yesterday_open(conn, USER_A, WAKE) == ()


@pytest.mark.parametrize(
    ("every", "listed"), [("day", True), ("week", False)], ids=["about the next date", "a nag about the one ticked"]
)
def test_an_earlier_date_ticked_after_the_reminder(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str, every: str, listed: bool
) -> None:
    """Monday's date is ticked after Tuesday's message: it is Tuesday's own date only for a daily item."""
    item_id = items.create(conn, USER_A, NOW, "secret title", dates={"on": items.Day(at(2, 0).date(), at(2, 0).date())}).item_id
    follow_up.set_repeat(conn, USER_A, item_id, NOW, 1, every)
    remind(ticking, database)
    run(database, "UPDATE outbox SET scheduled_for = %s", [DELIVERED])
    stop_reminding(database)

    states.done(conn, USER_A, item_id, "k1", at(3, 20), done_on=at(2, 0).date())

    assert follow_up.yesterday_open(conn, USER_A, WAKE) == ((item_id,) if listed else ())
    assert tick(ticking, WAKE) == int(listed)


def test_a_bill_paid_since_its_reminder_is_left_out_though_it_still_owes(
    conn: psycopg.Connection, ticking: psycopg.Connection, database: str
) -> None:
    owed = date(2026, 1, 3)
    item_id = items.create(conn, USER_A, NOW, "secret title", dates={"due": items.Day(owed, owed)}).item_id
    ledger.set_money(conn, USER_A, item_id, NOW, "owe", "PEN")
    follow_up.set_repeat(conn, USER_A, item_id, NOW, 1, "month")
    remind(ticking, database)
    stop_reminding(database)

    states.done(conn, USER_A, item_id, "k1", at(3, 20))

    assert follow_up.yesterday_open(conn, USER_A, WAKE) == ()
    assert tick(ticking, WAKE) == 0
