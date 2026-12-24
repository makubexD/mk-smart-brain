"""Repeats: what done, undo, skip and another date do to the dates (spec-follow-up.md section 6)."""

import uuid
from collections.abc import Iterator
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import psycopg
import pytest

from brain import availability, follow_up, follow_up_store, items, ledger, states
from brain.db.session import as_user
from conftest import USER_A, connect
from seed import SEEDS

LIMA = ZoneInfo("America/Lima")


def day(number: int, month: int = 3) -> date:
    return date(2026, month, number)


def at(on: date, hour: int = 10) -> datetime:
    return datetime.combine(on, time(hour), LIMA)


# Monday 2 March 2026.
MON = day(2)
NOW = at(MON)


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


def create(conn: psycopg.Connection, **dates: date) -> uuid.UUID:
    values = {role: items.Day(on, on) for role, on in dates.items()}
    return items.create(conn, USER_A, NOW, "x", dates=values).item_id


def repeating(
    conn: psycopg.Connection,
    every: int,
    unit: str,
    repeat_from: str = "date",
    up_to: int | None = None,
    **dates: date,
) -> uuid.UUID:
    item_id = create(conn, **dates)
    follow_up.set_repeat(conn, USER_A, item_id, NOW, every, unit, repeat_from, up_to)
    return item_id


def done(conn: psycopg.Connection, item_id: uuid.UUID, on: date, key: str = "") -> states.Done:
    return states.done(conn, USER_A, item_id, key or f"{item_id}:{on}", at(on))


def undo(conn: psycopg.Connection, item_id: uuid.UUID, completion: states.Done, on: date) -> bool:
    return states.undo_done(conn, USER_A, item_id, completion.completion_id, at(on, 11))


def run(database: str, query: str, params: list) -> list[tuple]:
    with psycopg.connect(database) as admin:
        return admin.execute(query, params).fetchall()


def dates(database: str, item_id: uuid.UUID) -> dict[str, date]:
    query = "SELECT role, first_day FROM item_date WHERE item_id = %s"
    return dict(run(database, query, [item_id]))


def completions(database: str, item_id: uuid.UUID) -> list[date]:
    query = "SELECT occurrence_on FROM completion WHERE item_id = %s AND undone_at IS NULL ORDER BY occurrence_on"
    return [row[0] for row in run(database, query, [item_id])]


def stored(database: str, item_id: uuid.UUID, columns: str) -> tuple:
    return run(database, f"SELECT {columns} FROM follow_up WHERE item_id = %s", [item_id])[0]


def test_n7_a_late_done_keeps_the_series_and_goes_past_today(conn: psycopg.Connection, database: str) -> None:
    item_id = repeating(conn, 15, "day", on=day(3))

    done(conn, item_id, day(22))

    assert completions(database, item_id) == [day(18)]
    assert dates(database, item_id) == {"on": day(2, 4)}


def test_n8_a_done_repeat_with_slack_starts_after_two_days_and_is_due_after_three(
    conn: psycopg.Connection, database: str
) -> None:
    item_id = repeating(conn, 2, "day", "done", 3, on=day(3))
    assert dates(database, item_id) == {"start": day(3), "due": day(4)}

    done(conn, item_id, day(10))

    assert dates(database, item_id) == {"start": day(12), "due": day(13)}


def test_a_repeat_with_slack_set_twice_changes_nothing(conn: psycopg.Connection, database: str) -> None:
    item_id = repeating(conn, 2, "day", "done", 3, due=day(10))

    follow_up.set_repeat(conn, USER_A, item_id, NOW, 2, "day", "done", 3)

    assert dates(database, item_id) == {"start": day(9), "due": day(10)}
    assert stored(database, item_id, "repeat_anchor") == (day(10),)


def test_n10_and_b6_the_same_done_tap_twice_moves_the_date_once(conn: psycopg.Connection, database: str) -> None:
    item_id = repeating(conn, 1, "week", on=day(3))

    first, again = done(conn, item_id, day(3), "k"), done(conn, item_id, day(3), "k")

    assert (first.new, again.new) == (True, False)
    assert completions(database, item_id) == [day(3)]
    assert dates(database, item_id) == {"on": day(10)}


def test_b7_two_dones_leave_the_item_open(conn: psycopg.Connection, database: str) -> None:
    item_id = repeating(conn, 1, "week", on=day(3))

    done(conn, item_id, day(3))
    done(conn, item_id, day(10))

    assert completions(database, item_id) == [day(3), day(10)]
    assert run(database, "SELECT state FROM item WHERE id = %s", [item_id]) == [("open",)]


def test_n13_and_b17_undo_brings_the_date_and_the_reminder_back_once(
    conn: psycopg.Connection, database: str
) -> None:
    item_id = repeating(conn, 1, "week", on=day(3))
    before = stored(database, item_id, "next_fire_at")

    completion = done(conn, item_id, day(3))
    assert stored(database, item_id, "next_fire_at") != before

    assert undo(conn, item_id, completion, MON) is True
    assert undo(conn, item_id, completion, MON) is False
    assert dates(database, item_id) == {"on": day(3)}
    assert stored(database, item_id, "next_fire_at") == before


def test_n21_a_daily_repeat_missed_one_day_closes_the_day_it_is_done(
    conn: psycopg.Connection, database: str
) -> None:
    item_id = repeating(conn, 1, "day", on=day(2))

    done(conn, item_id, day(3))

    assert completions(database, item_id) == [day(3)]
    assert dates(database, item_id) == {"on": day(4)}


def test_a_month_end_series_keeps_its_day(conn: psycopg.Connection, database: str) -> None:
    item_id = repeating(conn, 1, "month", on=day(31))
    moved = []

    for on in (day(31), day(30, 4), day(31, 5)):
        done(conn, item_id, on)
        moved.append(dates(database, item_id)["on"])

    assert moved == [day(30, 4), day(31, 5), day(30, 6)]


def test_an_early_done_repeat_undone_is_back_on_its_date(conn: psycopg.Connection, database: str) -> None:
    item_id = repeating(conn, 2, "day", "done", on=day(30))

    completion = done(conn, item_id, day(22))
    assert dates(database, item_id) == {"on": day(24)}

    undo(conn, item_id, completion, day(22))
    assert dates(database, item_id) == {"on": day(30)}


def test_two_dones_undone_oldest_first(conn: psycopg.Connection, database: str) -> None:
    item_id = repeating(conn, 2, "day", "done", on=day(3))
    first, second = done(conn, item_id, day(3)), done(conn, item_id, day(6))

    undo(conn, item_id, first, day(6))
    assert dates(database, item_id) == {"on": day(8)}

    undo(conn, item_id, second, day(6))
    assert dates(database, item_id) == {"on": day(5)}


def test_undo_of_a_repeat_with_slack_sets_both_dates(conn: psycopg.Connection, database: str) -> None:
    item_id = repeating(conn, 2, "day", "done", 3, on=day(3))

    completion = done(conn, item_id, day(10))
    undo(conn, item_id, completion, day(10))

    assert dates(database, item_id) == {"start": day(3), "due": day(4)}


def test_every_date_moves_and_a_clock_time_stays(conn: psycopg.Connection, database: str) -> None:
    values = {"on": items.At(at(day(3), 7)), "start": items.Day(day(2), day(2))}
    item_id = items.create(conn, USER_A, NOW, "x", dates=values).item_id
    follow_up.set_repeat(conn, USER_A, item_id, NOW, 1, "week")

    done(conn, item_id, day(3))

    query = "SELECT role, first_day, at FROM item_date WHERE item_id = %s ORDER BY role"
    assert run(database, query, [item_id]) == [("on", None, at(day(10), 7)), ("start", day(9), None)]


def test_a_repeat_on_an_item_with_no_date_starts_today_and_clearing_makes_it_one_off(
    conn: psycopg.Connection, database: str
) -> None:
    item_id = repeating(conn, 1, "day")
    assert dates(database, item_id) == {"on": MON}

    follow_up.set_repeat(conn, USER_A, item_id, NOW, None, None)
    done(conn, item_id, MON)

    assert stored(database, item_id, "repeat_every, repeat_anchor") == (None, None)
    assert run(database, "SELECT state FROM item WHERE id = %s", [item_id]) == [("done",)]


def test_done_clears_a_pause(conn: psycopg.Connection, database: str) -> None:
    item_id = repeating(conn, 1, "week", on=day(3))
    with psycopg.connect(database) as admin:
        admin.execute("UPDATE follow_up SET paused_until = %s WHERE item_id = %s", [at(day(20)), item_id])

    done(conn, item_id, day(3))

    assert stored(database, item_id, "paused_until") == (None,)


def test_skip_moves_to_the_next_occurrence_once(conn: psycopg.Connection, database: str) -> None:
    item_id = repeating(conn, 1, "week", on=day(3))

    assert follow_up.skip_once(conn, USER_A, item_id, NOW, day(3)) is True
    assert follow_up.skip_once(conn, USER_A, item_id, NOW, day(3)) is False

    assert dates(database, item_id) == {"on": day(10)}
    assert completions(database, item_id) == []


def test_skip_of_a_done_repeat_counts_from_today_or_its_date(conn: psycopg.Connection, database: str) -> None:
    item_id = repeating(conn, 2, "day", "done", 3, on=day(10))

    follow_up.skip_once(conn, USER_A, item_id, NOW, day(11))

    assert dates(database, item_id) == {"start": day(12), "due": day(13)}


def test_another_date_stays_within_the_occurrence(conn: psycopg.Connection, database: str) -> None:
    item_id = repeating(conn, 15, "day", on=day(3))

    assert follow_up.reschedule(conn, USER_A, item_id, NOW, day(6)) == day(3)
    for outside in (day(2), day(18)):
        with pytest.raises(ValueError):
            follow_up.reschedule(conn, USER_A, item_id, NOW, outside)
    assert dates(database, item_id) == {"on": day(6)}

    done(conn, item_id, day(4))
    assert completions(database, item_id) == [day(3)]
    assert dates(database, item_id) == {"on": day(18)}


def test_another_date_of_a_done_repeat_has_no_bound(conn: psycopg.Connection, database: str) -> None:
    item_id = repeating(conn, 2, "day", "done", on=day(3))

    follow_up.reschedule(conn, USER_A, item_id, NOW, day(1, 6))

    assert dates(database, item_id) == {"on": day(1, 6)}


def test_the_repeating_date_is_not_set_by_hand(conn: psycopg.Connection, database: str) -> None:
    item_id = repeating(conn, 1, "week", on=day(3))

    for role, value in (("on", items.Day(day(5), day(5))), ("on", None), ("due", items.Day(day(5), day(5)))):
        with pytest.raises(ValueError):
            items.set_date(conn, USER_A, item_id, NOW, role, value)
    items.set_date(conn, USER_A, item_id, NOW, "start", items.Day(MON, MON))
    items.set_date(conn, USER_A, item_id, NOW, "due", None)

    assert dates(database, item_id) == {"on": day(3), "start": MON}


@pytest.mark.parametrize(
    "direction, repeat_from, entry",
    [("owe", "date", "principal"), ("held", "date", None), ("advance", "date", None), ("owe", "done", None)],
    ids=["a debt with a balance", "held", "advance", "a done repeat"],
)
def test_a_repeat_money_cannot_take_is_refused(
    conn: psycopg.Connection, database: str, direction: str, repeat_from: str, entry: str | None
) -> None:
    item_id = create(conn, on=day(3))
    ledger.set_money(conn, USER_A, item_id, NOW, direction, "PEN")
    if entry:
        ledger.record(conn, USER_A, item_id, NOW, entry, 500, f"first:{item_id}")

    with pytest.raises(ValueError):
        follow_up.set_repeat(conn, USER_A, item_id, NOW, 1, "month", repeat_from)

    assert stored(database, item_id, "repeat_every") == (None,)


@pytest.mark.parametrize(
    "values",
    [
        (0, "day", "date", None),
        (1, "hour", "date", None),
        (1, "day", "later", None),
        (2, "day", "date", 3),
        (2, "day", "done", 2),
        (1, None, "date", None),
        (None, "day", "date", None),
    ],
    ids=["zero", "unit", "from", "slack on a date repeat", "no slack", "no unit", "no number"],
)
def test_a_bad_repeat_is_refused(conn: psycopg.Connection, database: str, values: tuple) -> None:
    item_id = create(conn, on=day(3))

    with pytest.raises(ValueError):
        follow_up.set_repeat(conn, USER_A, item_id, NOW, *values)

    assert stored(database, item_id, "repeat_every") == (None,)


def test_an_item_that_does_not_repeat_is_not_skipped(conn: psycopg.Connection) -> None:
    item_id = create(conn, on=day(3))

    assert follow_up.skip_once(conn, USER_A, item_id, NOW, day(3)) is False


def test_an_overdue_repeat_takes_another_day_and_one_skip_of_this_week(
    conn: psycopg.Connection, database: str
) -> None:
    moved = repeating(conn, 1, "week", on=MON)
    skipped = repeating(conn, 1, "week", on=MON)
    later = at(day(10))

    follow_up.reschedule(conn, USER_A, moved, later, day(12))
    assert follow_up.skip_once(conn, USER_A, skipped, later, MON)

    with psycopg.connect(database) as admin:
        query = "SELECT first_day FROM item_date WHERE item_id = %s"
        assert admin.execute(query, [moved]).fetchone() == (day(12),)
        assert admin.execute(query, [skipped]).fetchone() == (day(16),)


@pytest.mark.parametrize("answer", ["keep", "reschedule"])
def test_keep_or_another_date_ends_a_snooze(conn: psycopg.Connection, database: str, answer: str) -> None:
    item_id = create(conn, on=day(5))
    follow_up.snooze(conn, USER_A, item_id, NOW, "date", 0, day(25))

    if answer == "keep":
        follow_up.keep(conn, USER_A, item_id, at(MON, 11))
    else:
        follow_up.reschedule(conn, USER_A, item_id, at(MON, 11), day(6))

    assert follow_up.next_reminder(conn, USER_A, item_id) < at(day(25))


def test_a_retried_payment_and_reversal_are_no_new_response(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, on=day(5))
    ledger.set_money(conn, USER_A, item_id, NOW, "owe", "PEN")
    ledger.record(conn, USER_A, item_id, NOW, "principal", 500, "principal")
    paid = ledger.record(conn, USER_A, item_id, NOW, "repayment", 100, "pay")
    ledger.record(conn, USER_A, item_id, at(day(4)), "repayment", 100, "pay")

    def responded_at():
        with psycopg.connect(database) as admin:
            query = "SELECT last_response_at FROM follow_up WHERE item_id = %s"
            return admin.execute(query, [item_id]).fetchone()[0]

    assert responded_at() == NOW

    ledger.reverse(conn, USER_A, paid.entry_id, at(day(4)), "back")
    ledger.reverse(conn, USER_A, paid.entry_id, at(day(5)), "back")

    assert responded_at() == at(day(4))
