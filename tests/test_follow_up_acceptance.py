"""Acceptance of follow-up: the operations, then the ticker's passes (spec-follow-up.md section 9).

The cases of N1-N21 that run end to end through operations and `tick` in earlier files are not repeated here:
N1, N2, N3, N18 and N16's rows in `test_ticker.py` (N16's grants in `test_follow_up_schema.py`), N15 in
`test_ticker_process.py`, N17 and the tick half of N21 in `test_morning_check.py`.

A message is delivered by setting `delivered_at`. The preset week sleeps from 22:00 to 09:00, works Monday to Friday
from 9 to 18 and has lunch from 13 to 14.
"""

import uuid
from collections.abc import Callable, Iterator
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import psycopg
import pytest

from brain import accounts, availability, follow_up, follow_up_store, items, ledger, lists, schedule, states, ticker
from brain.clock import FixedClock
from brain.db.session import as_user
from conftest import USER_A, connect
from seed import SEEDS

LIMA = ZoneInfo("America/Lima")


def day(number: int) -> date:
    """Counted from 1 March 2026, so 34 is 3 April; the 2nd is a Monday."""
    return date(2026, 3, 1) + timedelta(days=number - 1)


def at(number: int, hour: int = 18, minute: int = 0) -> datetime:
    return datetime.combine(day(number), time(hour, minute), LIMA)


NOW = at(2, 10)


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


@pytest.fixture
def ticking(database: str) -> Iterator[psycopg.Connection]:
    with connect(database, "ticker") as conn:
        yield conn


def create(conn: psycopg.Connection, urgent: bool = False, **days: int) -> uuid.UUID:
    dates = {role: items.Day(day(number), day(number)) for role, number in days.items()}
    return items.create(conn, USER_A, NOW, "x", dates=dates, urgent=urgent).item_id


def create_shared(conn: psycopg.Connection) -> uuid.UUID:
    """An item done with another person, who can take turns."""
    item_id = create(conn)
    person = lists.add(conn, USER_A, "person", "p")
    items.add_person(conn, USER_A, item_id, NOW, person, "with")
    return item_id


def run(database: str, query: str, params: list | None = None) -> list[tuple]:
    with psycopg.connect(database) as admin:
        cursor = admin.execute(query, params)
        return cursor.fetchall() if cursor.description else []


@pytest.fixture
def walk(database: str, ticking: psycopg.Connection) -> Callable[..., list[tuple[datetime, str]]]:
    """A pass every hour from `start` to `end`, each delivered. Returns the item's (instant, kind) of those passes.

    `respond` is called with the instant of each message of the item, right after it.
    """

    def walk(
        item_id: uuid.UUID,
        start: datetime,
        end: datetime,
        respond: Callable[[datetime], object] | None = None,
        delivered: bool = True,
    ) -> list[tuple[datetime, str]]:
        query = (
            "SELECT a.scheduled_for, a.kind FROM follow_up_attempt AS a JOIN follow_up AS f ON f.id = a.follow_up_id"
            " WHERE f.item_id = %s AND a.fired_at = %s"
        )
        sent = []
        instant = start
        while instant <= end:
            ticker.tick(ticking, FixedClock(instant), {})
            if delivered:
                update = "UPDATE outbox SET status = 'sent', delivered_at = %s WHERE delivered_at IS NULL"
                run(database, update, [instant])
            for message in run(database, query, [item_id, instant]):
                sent.append(message)
                if respond:
                    respond(instant)
            instant += timedelta(hours=1)
        return sent

    return walk


def state(database: str, item_id: uuid.UUID) -> str:
    return run(database, "SELECT state FROM item WHERE id = %s", [item_id])[0][0]


def dates(database: str, item_id: uuid.UUID) -> dict[str, date]:
    return dict(run(database, "SELECT role, first_day FROM item_date WHERE item_id = %s", [item_id]))


def next_fire_at(database: str, item_id: uuid.UUID) -> datetime | None:
    return run(database, "SELECT next_fire_at FROM follow_up WHERE item_id = %s", [item_id])[0][0]


def reminders(*instants: datetime) -> list[tuple[datetime, str]]:
    return [(instant, "reminder") for instant in instants]


# The first week of a daily item that is ignored: evenings, and the morning at the weekend.
FIRST_WEEK = reminders(at(2), at(3), at(4), at(5), at(6), at(7, 9), at(8, 9))


def test_n4_the_eighth_day_with_a_message_asks_and_the_item_stays_open(conn, database, walk) -> None:
    item_id = create(conn, on=2)

    assert walk(item_id, NOW, at(16, 19)) == [*FIRST_WEEK, (at(9), "ask"), (at(16), "ask")]
    assert state(database, item_id) == "open"


def test_n5_ten_days_of_failed_sends_ask_nothing_and_close_nothing(conn, database, walk) -> None:
    item_id = create(conn, on=2)

    sent = walk(item_id, NOW, at(11, 19), delivered=False)

    assert [kind for _, kind in sent] == ["reminder"] * 10
    assert state(database, item_id) == "open"
    assert next_fire_at(database, item_id) > at(11, 19)


def test_n6_the_third_snooze_asks_and_no_date_moves(conn, database, walk) -> None:
    item_id = create(conn, on=2)

    snoozes = [follow_up.snooze(conn, USER_A, item_id, at(2, 19), "tomorrow", revision) for revision in range(3)]

    assert [snoozed.ask for snoozed in snoozes] == [False, False, True]
    assert walk(item_id, at(2, 19), at(3, 19)) == reminders(at(3))
    assert dates(database, item_id) == {"on": day(2)}


def test_n7_a_15_day_repeat_done_late_stays_on_its_series(conn, database, walk) -> None:
    item_id = create(conn, on=3)
    follow_up.set_repeat(conn, USER_A, item_id, NOW, 15, "day")

    states.done(conn, USER_A, item_id, "k1", at(22, 10))

    assert dates(database, item_id) == {"on": day(33)}
    assert walk(item_id, at(22, 10), at(33, 19)) == reminders(at(33))


def test_n8_a_repeat_of_2_or_3_days_starts_after_2_and_is_due_after_3(conn, database, walk) -> None:
    item_id = create(conn, on=3)
    follow_up.set_repeat(conn, USER_A, item_id, NOW, 2, "day", "done", 3)

    states.done(conn, USER_A, item_id, "k1", at(10, 10))

    assert dates(database, item_id) == {"start": day(12), "due": day(13)}
    assert walk(item_id, at(10, 10), at(12, 19)) == reminders(at(12))


def test_n9_a_bill_two_months_unpaid_then_paid_once_still_reminds(conn, database, walk) -> None:
    january = date(2026, 1, 15)
    item_id = items.create(conn, USER_A, NOW, "x", dates={"on": items.Day(january, january)}).item_id
    ledger.set_money(conn, USER_A, item_id, NOW, "owe", "PEN")
    follow_up.set_repeat(conn, USER_A, item_id, NOW, 1, "month")
    assert follow_up.owed(conn, USER_A, item_id, NOW) == [january, date(2026, 2, 15)]

    ledger.record(conn, USER_A, item_id, NOW, "occurrence_payment", 500, "k1")

    assert follow_up.owed(conn, USER_A, item_id, NOW) == [date(2026, 2, 15)]
    assert walk(item_id, NOW, at(2, 19)) == reminders(at(2))


def test_n10_the_same_done_tap_twice_moves_the_date_once(conn, database, walk) -> None:
    item_id = create(conn, on=3)
    follow_up.set_repeat(conn, USER_A, item_id, NOW, 1, "week")

    taps = [states.done(conn, USER_A, item_id, "k1", at(3, 10)) for _ in range(2)]

    assert [tap.new for tap in taps] == [True, False]
    assert dates(database, item_id) == {"on": day(10)}
    assert walk(item_id, at(3, 10), at(10, 19)) == reminders(at(10))


def test_n11_a_weekly_turn_is_silent_the_other_week_and_tells_once_on_return(conn, walk) -> None:
    item_id = create_shared(conn)
    follow_up.set_turn(conn, USER_A, item_id, NOW, 7, day(2))

    assert walk(item_id, NOW, at(16, 19)) == [(at(2), "turn"), (at(16), "turn")]


def test_n12_a_waiting_item_reminds_after_the_other_is_done_and_not_once_undone(conn, walk) -> None:
    awaited, waiter = create(conn), create(conn, on=2)
    follow_up.set_wait(conn, USER_A, waiter, NOW, awaited)
    assert walk(waiter, NOW, at(3, 10)) == []

    done = states.done(conn, USER_A, awaited, "k1", at(3, 11))
    assert walk(waiter, at(3, 11), at(3, 19)) == reminders(at(3))

    states.undo_done(conn, USER_A, awaited, done.completion_id, at(3, 20))
    assert walk(waiter, at(3, 20), at(6, 19)) == []


def test_n13_done_then_undo_brings_the_date_and_the_next_reminder_back(conn, database, walk) -> None:
    item_id = create(conn, on=4)
    before = dates(database, item_id), next_fire_at(database, item_id)
    done = states.done(conn, USER_A, item_id, "k1", NOW)

    states.undo_done(conn, USER_A, item_id, done.completion_id, NOW)

    assert (dates(database, item_id), next_fire_at(database, item_id)) == before
    assert walk(item_id, NOW, at(4, 19)) == reminders(at(4))


def test_n14_sleep_moves_the_reminder(conn, walk) -> None:
    item_id = create(conn, on=3)
    availability.set_moment(conn, USER_A, NOW, item_id, "any")

    later = schedule.Block("sleep", (1, 2, 3, 4, 5, 6, 7), time(22), time(11))
    availability.set_blocks(conn, USER_A, NOW, "sleep", [later])

    assert walk(item_id, NOW, at(3, 12)) == reminders(at(3, 11))


def test_n14_a_zone_change_moves_the_reminder(conn, walk) -> None:
    item_id = create(conn, on=3)

    accounts.set_timezone(conn, USER_A, "Europe/Madrid", NOW)

    # 18:00 in Madrid is 12:00 in Lima.
    assert walk(item_id, NOW, at(3, 13)) == reminders(at(3, 12))


def test_n14_a_trip_moves_the_reminder(conn, walk) -> None:
    item_id = create(conn, on=10)
    availability.set_needs_home(conn, USER_A, NOW, item_id, True)

    availability.add_trip(conn, USER_A, NOW, day(9), day(12))

    assert walk(item_id, NOW, at(13, 19)) == reminders(at(13))


def test_n19_an_unanswered_question_with_a_later_due_is_daily_from_3_days_before(conn, walk) -> None:
    item_id = create(conn, on=2, due=20)

    sent = walk(item_id, NOW, at(30, 19))

    asked = [(at(9), "ask"), (at(16), "ask")]
    assert sent == [*FIRST_WEEK, *asked, *reminders(at(17), at(18), at(19), at(20)), (at(23), "ask"), (at(30), "ask")]


def escalate_until_asked(conn: psycopg.Connection, walk: Callable) -> uuid.UUID:
    item_id = create(conn, on=2)
    follow_up.set_on_ignore(conn, USER_A, item_id, NOW, "escalate")

    sent = walk(item_id, NOW, at(9, 19))

    assert sent[:6] == reminders(at(2), at(3), at(4, 13), at(4), at(4, 21), at(5, 13))
    assert sent[-1] == (at(9), "ask")
    return item_id


def test_n20_an_escalating_item_asks_on_day_8_and_is_not_urgent_after(conn, walk) -> None:
    item_id = escalate_until_asked(conn, walk)

    # Urgent, it would go at lunch and three hours later; asked, it waits a week.
    assert walk(item_id, at(9, 20), at(12, 19)) == []


def test_n20_keep_starts_the_escalation_over(conn, walk) -> None:
    item_id = escalate_until_asked(conn, walk)

    follow_up.keep(conn, USER_A, item_id, at(9, 19))

    assert walk(item_id, at(9, 20), at(12, 14)) == reminders(at(10), at(11), at(12, 13))


def test_n20_keep_tapped_days_later_reminds_from_the_tap(conn, walk) -> None:
    item_id = escalate_until_asked(conn, walk)

    follow_up.keep(conn, USER_A, item_id, at(12, 19))

    assert walk(item_id, at(12, 20), at(14, 9)) == reminders(at(12, 19), at(13), at(14, 9))


def test_n21_a_daily_repeat_missed_one_day_then_done_closes_that_day(conn, database, walk) -> None:
    item_id = create(conn, on=2)
    follow_up.set_repeat(conn, USER_A, item_id, NOW, 1, "day")
    assert walk(item_id, NOW, at(3, 10)) == reminders(at(2))

    states.done(conn, USER_A, item_id, "k1", at(3, 11))

    assert run(database, "SELECT occurrence_on FROM completion") == [(day(3),)]
    assert walk(item_id, at(3, 11), at(4, 19)) == reminders(at(4))


def test_example_1_a_call_reminded_from_a_date_before_the_appointment(conn, walk) -> None:
    item_id = create(conn, start=5, due=20)

    assert walk(item_id, NOW, at(6, 19)) == reminders(at(5), at(6))


def test_example_4_money_to_send_once_paid(conn, walk) -> None:
    pay_day, transfer = create(conn), create(conn)
    follow_up.set_pace(conn, USER_A, transfer, NOW, 1, "day")
    follow_up.set_wait(conn, USER_A, transfer, NOW, pay_day)
    assert walk(transfer, NOW, at(4, 9)) == []

    states.done(conn, USER_A, pay_day, "k1", at(4, 10))

    assert walk(transfer, at(4, 10), at(4, 19)) == reminders(at(4))


def test_example_8_flowers_every_15_days(conn, walk) -> None:
    item_id = create(conn, on=3)
    follow_up.set_repeat(conn, USER_A, item_id, NOW, 15, "day")

    sent = walk(item_id, NOW, at(18, 19), lambda instant: states.done(conn, USER_A, item_id, str(instant), instant))

    assert sent == reminders(at(3), at(18))


def test_example_11_a_lamp_hourly_and_never_in_sleep(conn, walk) -> None:
    item_id = create(conn)
    availability.set_moment(conn, USER_A, NOW, item_id, "any")
    follow_up.set_pace(conn, USER_A, item_id, NOW, 1, "hour")
    follow_up.set_on_ignore(conn, USER_A, item_id, NOW, "never")

    sent = walk(item_id, NOW, at(3, 11))

    awake = [*(at(2, hour) for hour in range(10, 22)), *(at(3, hour) for hour in range(9, 12))]
    assert sent == reminders(*awake)


def test_example_13_work_objectives_daily_on_working_days(conn, walk) -> None:
    item_id = create(conn, on=2)
    availability.set_moment(conn, USER_A, NOW, item_id, "work")
    follow_up.set_repeat(conn, USER_A, item_id, NOW, 1, "day")

    sent = walk(item_id, NOW, at(9, 19), lambda instant: states.done(conn, USER_A, item_id, str(instant), instant))

    assert sent == reminders(at(2, 10), at(3, 9), at(4, 9), at(5, 9), at(6, 9), at(9, 9))


def test_example_14_write_to_a_parent_every_2_or_3_days_from_the_last_time(conn, walk) -> None:
    item_id = create(conn, on=3)
    follow_up.set_repeat(conn, USER_A, item_id, NOW, 2, "day", "done", 3)

    sent = walk(item_id, NOW, at(7, 19), lambda instant: states.done(conn, USER_A, item_id, str(instant), instant))

    assert sent == reminders(at(3), at(5), at(7, 9))


def test_example_15_pet_care_every_other_week(conn, walk) -> None:
    item_id = create_shared(conn)
    follow_up.set_turn(conn, USER_A, item_id, NOW, 7, day(2))
    follow_up.set_pace(conn, USER_A, item_id, NOW, 1, "day")
    follow_up.set_on_ignore(conn, USER_A, item_id, NOW, "never")

    sent = walk(item_id, NOW, at(17, 19))

    assert [(instant.astimezone(LIMA).date(), kind) for instant, kind in sent] == [
        (day(2), "turn"),
        *[(day(number), "reminder") for number in range(3, 9)],
        (day(16), "turn"),
        (day(17), "reminder"),
    ]


def test_example_16_an_urgent_purchase_with_no_date_starts_at_once_and_is_daily(conn, walk) -> None:
    item_id = create(conn, urgent=True)

    # Urgent goes at lunch when lunch is not personal time.
    assert walk(item_id, NOW, at(3, 14)) == reminders(at(2, 13), at(3, 13))
