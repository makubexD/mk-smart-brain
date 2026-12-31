"""Pace, turn, wait and the next reminder of an item (spec-follow-up.md sections 4, 6 and 8)."""

import uuid
from collections.abc import Callable, Iterator
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import psycopg
import pytest

from brain import availability, follow_up, follow_up_store, items, lists, states, ticker
from brain.clock import FixedClock
from brain.db.session import as_user
from brain.errors import NotFound
from conftest import USER_A, USER_B, connect
from seed import SEEDS

LIMA = ZoneInfo("America/Lima")
# Monday 2 March 2026.
MON, TUE, NEXT_MON = (date(2026, 3, number) for number in (2, 3, 9))


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), LIMA)


NOW, LATER = at(MON, 10), at(MON, 11)


@pytest.fixture(autouse=True)
def no_holidays(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(follow_up_store, "_holidays", dict)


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


def create(conn: psycopg.Connection, on: date | None = TUE, user_id: uuid.UUID = USER_A) -> uuid.UUID:
    dates = {"on": items.Day(on, on)} if on else {}
    return items.create(conn, user_id, NOW, "x", dates=dates).item_id


def shared(conn: psycopg.Connection) -> uuid.UUID:
    """An item with no date, done with another person."""
    item_id = create(conn, on=None)
    person = lists.add(conn, USER_A, "person", "p")
    items.add_person(conn, USER_A, item_id, NOW, person, "with")
    return item_id


def stored(database: str, item_id: uuid.UUID, columns: str) -> tuple:
    with psycopg.connect(database) as admin:
        return admin.execute(f"SELECT {columns} FROM follow_up WHERE item_id = %s", [item_id]).fetchone()


def next_reminder(conn: psycopg.Connection, item_id: uuid.UUID) -> datetime | None:
    return follow_up.next_reminder(conn, USER_A, item_id)


def test_a_pace_is_set_and_cleared(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, on=None)

    follow_up.set_pace(conn, USER_A, item_id, LATER, 2, "hour")
    assert stored(database, item_id, "pace_every, pace_unit, last_response_at") == (2, "hour", LATER)
    assert next_reminder(conn, item_id) == at(MON, 18)

    follow_up.set_pace(conn, USER_A, item_id, LATER, None, None)
    assert stored(database, item_id, "pace_every, pace_unit") == (None, None)
    assert next_reminder(conn, item_id) == at(NEXT_MON, 18)


def test_what_ignoring_leads_to_is_set_and_cleared(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn)

    follow_up.set_on_ignore(conn, USER_A, item_id, LATER, "escalate")
    assert stored(database, item_id, "on_ignore") == ("escalate",)

    follow_up.set_on_ignore(conn, USER_A, item_id, LATER, None)
    assert stored(database, item_id, "on_ignore") == ("ask",)


def test_a_turn_is_set_and_cleared(conn: psycopg.Connection, database: str) -> None:
    item_id = shared(conn)

    follow_up.set_turn(conn, USER_A, item_id, LATER, 7)
    assert stored(database, item_id, "turn_days, turn_anchor") == (7, MON)
    assert next_reminder(conn, item_id) == at(MON, 18)

    follow_up.set_turn(conn, USER_A, item_id, LATER, None)
    assert stored(database, item_id, "turn_days, turn_anchor") == (None, None)
    assert next_reminder(conn, item_id) == at(NEXT_MON, 18)


def test_n11_the_other_persons_week_is_silent_and_swapping_twice_moves_once(
    conn: psycopg.Connection, database: str
) -> None:
    item_id = shared(conn)
    follow_up.set_turn(conn, USER_A, item_id, NOW, 7, MON)

    assert follow_up.swap_turn(conn, USER_A, item_id, LATER, MON) is True
    assert next_reminder(conn, item_id) == at(NEXT_MON, 18)

    assert follow_up.swap_turn(conn, USER_A, item_id, at(MON, 12), MON) is False
    assert stored(database, item_id, "turn_anchor, last_response_at") == (NEXT_MON, LATER)


def test_a_wait_is_set_and_cleared_and_leaves_the_awaited_item_alone(conn: psycopg.Connection, database: str) -> None:
    waiter, awaited = create(conn), create(conn)
    with psycopg.connect(database) as admin:
        before = admin.execute("SELECT updated_at FROM item WHERE id = %s", [awaited]).fetchone()

    follow_up.set_wait(conn, USER_A, waiter, LATER, awaited)
    assert stored(database, waiter, "waits_for_item_id, waits_since") == (awaited, LATER)
    assert next_reminder(conn, waiter) is None
    assert stored(database, awaited, "last_response_at") == (None,)
    with psycopg.connect(database) as admin:
        assert admin.execute("SELECT updated_at FROM item WHERE id = %s", [awaited]).fetchone() == before

    follow_up.set_wait(conn, USER_A, waiter, at(MON, 12), awaited)
    assert stored(database, waiter, "waits_since") == (LATER,)

    follow_up.set_wait(conn, USER_A, waiter, LATER, None)
    assert stored(database, waiter, "waits_for_item_id, waits_since") == (None, None)
    assert next_reminder(conn, waiter) == at(TUE, 18)


@pytest.mark.parametrize("length", [1, 2, 3])
def test_a_wait_that_comes_back_to_the_item_is_refused(conn: psycopg.Connection, database: str, length: int) -> None:
    chain = [create(conn) for _ in range(length)]
    for waiter, awaited in zip(chain, chain[1:], strict=False):
        follow_up.set_wait(conn, USER_A, waiter, NOW, awaited)

    with pytest.raises(ValueError):
        follow_up.set_wait(conn, USER_A, chain[-1], LATER, chain[0])

    assert stored(database, chain[-1], "waits_for_item_id, last_response_at") == (None, None)


def test_waiting_for_an_item_that_is_not_open_is_refused(conn: psycopg.Connection) -> None:
    waiter, awaited = create(conn), create(conn)
    states.drop(conn, USER_A, awaited, NOW)

    with pytest.raises(ValueError):
        follow_up.set_wait(conn, USER_A, waiter, LATER, awaited)


@pytest.mark.parametrize(
    "call",
    [
        lambda c, i: follow_up.set_pace(c, USER_A, i, LATER, 0, "hour"),
        lambda c, i: follow_up.set_pace(c, USER_A, i, LATER, 1001, "day"),
        lambda c, i: follow_up.set_pace(c, USER_A, i, LATER, True, "day"),
        lambda c, i: follow_up.set_pace(c, USER_A, i, LATER, 1, "week"),
        lambda c, i: follow_up.set_pace(c, USER_A, i, LATER, 1, None),
        lambda c, i: follow_up.set_pace(c, USER_A, i, LATER, None, "day"),
        lambda c, i: follow_up.set_on_ignore(c, USER_A, i, LATER, "always"),
        lambda c, i: follow_up.set_turn(c, USER_A, i, LATER, 0),
        lambda c, i: follow_up.set_turn(c, USER_A, i, LATER, 7, NOW),
        lambda c, i: follow_up.set_turn(c, USER_A, i, LATER, None, MON),
    ],
    ids=["zero", "too long", "a flag", "unit", "no unit", "no number", "on ignore", "turn", "instant", "lone day"],
)
def test_a_bad_value_is_refused(
    conn: psycopg.Connection, database: str, call: Callable[[psycopg.Connection, uuid.UUID], None]
) -> None:
    item_id = shared(conn)

    with pytest.raises(ValueError):
        call(conn, item_id)

    assert stored(database, item_id, "pace_every, turn_days, on_ignore") == (None, None, "ask")


def test_the_rhythm_has_the_turns(conn: psycopg.Connection) -> None:
    item_id = shared(conn)
    follow_up.set_turn(conn, USER_A, item_id, NOW, 7, MON)

    assert follow_up.rhythm(conn, USER_A, item_id).turns == (7, MON)


def test_the_rhythm_has_ignoring_and_a_wait_until_the_awaited_is_done(conn: psycopg.Connection) -> None:
    item_id, other = create(conn), create(conn)
    follow_up.set_on_ignore(conn, USER_A, item_id, NOW, "never")
    follow_up.set_wait(conn, USER_A, item_id, NOW, other)

    before = follow_up.rhythm(conn, USER_A, item_id)
    assert (before.on_ignore, before.awaited_id) == ("never", other)
    states.done(conn, USER_A, other, "done", LATER)
    assert follow_up.rhythm(conn, USER_A, item_id).awaited_id is None


def test_a_turn_needs_a_person_to_take_turns_with(conn: psycopg.Connection) -> None:
    item_id = create(conn)

    with pytest.raises(ValueError):
        follow_up.set_turn(conn, USER_A, item_id, LATER, 7)


@pytest.mark.parametrize(
    "call",
    [
        lambda c, mine, theirs: follow_up.set_pace(c, USER_A, theirs, LATER, 1, "day"),
        lambda c, mine, theirs: follow_up.set_on_ignore(c, USER_A, theirs, LATER, "never"),
        lambda c, mine, theirs: follow_up.set_turn(c, USER_A, theirs, LATER, 7),
        lambda c, mine, theirs: follow_up.swap_turn(c, USER_A, theirs, LATER, MON),
        lambda c, mine, theirs: follow_up.set_wait(c, USER_A, theirs, LATER, mine),
        lambda c, mine, theirs: follow_up.set_wait(c, USER_A, mine, LATER, theirs),
        lambda c, mine, theirs: follow_up.next_reminder(c, USER_A, theirs),
    ],
    ids=["pace", "on ignore", "turn", "swap", "wait of theirs", "wait for theirs", "next reminder"],
)
def test_another_users_item_is_not_found(
    conn: psycopg.Connection, call: Callable[[psycopg.Connection, uuid.UUID, uuid.UUID], None]
) -> None:
    mine, theirs = create(conn), create(conn, user_id=USER_B)

    with pytest.raises(NotFound):
        call(conn, mine, theirs)


def test_recompute_writes_the_next_reminder_again(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn)
    with psycopg.connect(database) as admin:
        admin.execute("UPDATE follow_up SET next_fire_at = NULL")

    follow_up.recompute(conn, USER_A, NOW)

    assert next_reminder(conn, item_id) == at(TUE, 18)


def test_the_rhythm_of_an_item(conn: psycopg.Connection) -> None:
    bare, paced, repeating = create(conn), create(conn), create(conn)
    follow_up.set_pace(conn, USER_A, paced, NOW, 2, "hour")
    follow_up.set_repeat(conn, USER_A, repeating, NOW, 2, "day", "done", 3)

    assert follow_up.rhythm(conn, USER_A, bare) == follow_up.Rhythm(None, None, None, "ask", None)
    assert follow_up.rhythm(conn, USER_A, paced) == follow_up.Rhythm((2, "hour"), None, None, "ask", None)
    assert follow_up.rhythm(conn, USER_A, repeating) == follow_up.Rhythm(None, (2, "day", 3, "done"), None, "ask", None)
    with pytest.raises(NotFound):
        follow_up.rhythm(conn, USER_B, bare)


def daily_waiter(conn: psycopg.Connection, awaited_repeats_monthly: bool = False) -> tuple[uuid.UUID, uuid.UUID]:
    """A daily item and the item it waits for, the awaited one done and then the daily one."""
    waiter, awaited = create(conn), create(conn)
    follow_up.set_repeat(conn, USER_A, waiter, NOW, 1, "day", "date", None)
    if awaited_repeats_monthly:
        follow_up.set_repeat(conn, USER_A, awaited, NOW, 1, "month", "date", None)
    follow_up.set_wait(conn, USER_A, waiter, NOW, awaited)
    states.done(conn, USER_A, awaited, "awaited", LATER)
    states.done(conn, USER_A, waiter, "waiter", at(MON, 12))
    return waiter, awaited


def test_a_wait_on_a_done_one_off_item_stays_over(conn: psycopg.Connection) -> None:
    waiter, _ = daily_waiter(conn)

    assert next_reminder(conn, waiter) is not None
    assert follow_up.rhythm(conn, USER_A, waiter).awaited_id is None


def test_undoing_the_done_of_the_awaited_item_brings_the_wait_back(conn: psycopg.Connection, database: str) -> None:
    waiter, awaited = daily_waiter(conn)
    with psycopg.connect(database) as admin:
        query = "SELECT id FROM completion WHERE item_id = %s"
        completion_id = admin.execute(query, [awaited]).fetchone()[0]

    states.undo_done(conn, USER_A, awaited, completion_id, at(MON, 13))

    assert next_reminder(conn, waiter) is None
    assert follow_up.rhythm(conn, USER_A, waiter).awaited_id == awaited


def test_the_ticker_reminds_after_a_wait_on_a_done_one_off_item(conn: psycopg.Connection, database: str) -> None:
    waiter, _ = daily_waiter(conn)
    due = next_reminder(conn, waiter)
    assert due is not None

    with connect(database, "ticker") as ticking:
        ticker.tick(ticking, FixedClock(due), {})

    with psycopg.connect(database) as admin:
        queued = admin.execute("SELECT count(*) FROM outbox WHERE item_id = %s", [waiter]).fetchone()[0]
    assert queued == 1


def test_a_repeating_item_waits_again_for_a_repeating_item(conn: psycopg.Connection) -> None:
    waiter, awaited = daily_waiter(conn, awaited_repeats_monthly=True)

    assert next_reminder(conn, waiter) is None
    assert follow_up.rhythm(conn, USER_A, waiter).awaited_id == awaited


def tap(
    conn: psycopg.Connection, database: str, item_id: uuid.UUID, when: datetime, choice: str = "hour"
) -> follow_up.Snoozed:
    revision = stored(database, item_id, "snooze_revision")[0]
    return follow_up.snooze(conn, USER_A, item_id, when, choice, revision)


@pytest.mark.parametrize(
    ("tapped", "urgent", "expected"),
    [(at(MON, 23, 5), False, at(TUE, 0, 5)), (NOW, False, LATER), (at(MON, 23, 5), True, at(TUE, 0, 5))],
    ids=["into sleep", "into work", "urgent"],
)
def test_one_hour_is_sent_in_one_hour(
    conn: psycopg.Connection, database: str, tapped: datetime, urgent: bool, expected: datetime
) -> None:
    item_id = items.create(conn, USER_A, NOW, "x", dates={"on": items.Day(MON, MON)}, urgent=urgent).item_id

    tap(conn, database, item_id, tapped)

    assert next_reminder(conn, item_id) == expected


def test_undoing_one_hour_puts_the_earlier_pause_back_as_it_was(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, on=MON)
    tap(conn, database, item_id, at(MON, 22, 30))
    second = tap(conn, database, item_id, at(MON, 23, 5))

    assert follow_up.undo_snooze(conn, USER_A, item_id, at(MON, 23, 6), second)

    assert stored(database, item_id, "paused_until, paused_exact") == (at(MON, 23, 30), True)
    assert next_reminder(conn, item_id) == at(MON, 23, 30)


def test_tomorrow_after_one_hour_waits_for_an_allowed_instant(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, on=MON)
    tap(conn, database, item_id, at(MON, 23, 5))

    tap(conn, database, item_id, at(MON, 23, 6), "tomorrow")

    assert stored(database, item_id, "paused_exact") == (False,)
    assert next_reminder(conn, item_id) == at(TUE, 18)


def test_one_hour_does_not_bring_back_a_waiting_item(conn: psycopg.Connection, database: str) -> None:
    waiter = create(conn, on=None)
    follow_up.set_wait(conn, USER_A, waiter, NOW, create(conn, on=None))

    tap(conn, database, waiter, NOW)

    assert next_reminder(conn, waiter) is None


def test_a_trip_that_pauses_the_item_holds_one_hour_back(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, on=MON)
    availability.add_trip(conn, USER_A, NOW, TUE, TUE)
    availability.set_needs_home(conn, USER_A, NOW, item_id, True)

    tap(conn, database, item_id, at(MON, 23, 5))

    assert next_reminder(conn, item_id) == at(date(2026, 3, 4), 18)


def test_after_the_exact_message_the_next_follows_the_normal_rules(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, on=MON)
    tap(conn, database, item_id, at(MON, 23, 5))

    with connect(database, "ticker") as ticking:
        ticker.tick(ticking, FixedClock(at(TUE, 0, 5)), {})

    with psycopg.connect(database) as admin:
        queued = admin.execute("SELECT scheduled_for FROM outbox WHERE item_id = %s", [item_id]).fetchall()
    assert queued == [(at(TUE, 0, 5),)]
    assert next_reminder(conn, item_id) == at(date(2026, 3, 4), 18)
