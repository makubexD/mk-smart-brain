"""Snooze and the answers to the question of ignored reminders (spec-follow-up.md sections 4 and 5)."""

import uuid
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import psycopg
import pytest

from brain import availability, follow_up, follow_up_store, items, states
from brain.db.session import as_user
from brain.errors import NotFound
from conftest import USER_A, USER_B, connect
from seed import SEEDS

LIMA = ZoneInfo("America/Lima")
# Monday 2 March 2026.
MON, TUE, FRI = date(2026, 3, 2), date(2026, 3, 3), date(2026, 3, 6)


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), LIMA)


# At work, and after it.
NOW, EVENING = at(MON, 10), at(MON, 19)


@pytest.fixture(autouse=True)
def no_holidays(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(follow_up_store, "_holidays", lambda: {})


@pytest.fixture
def database(fresh_database: str) -> str:
    with psycopg.connect(fresh_database) as admin:
        SEEDS["app_user"](admin, USER_A)
        SEEDS["app_user"](admin, USER_B)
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


def stored(database: str, item_id: uuid.UUID) -> tuple:
    """(paused_until, snooze_count, snooze_revision, last_response_at)"""
    query = (
        "SELECT paused_until, snooze_count, snooze_revision, last_response_at FROM follow_up WHERE item_id = %s"
    )
    with psycopg.connect(database) as admin:
        return admin.execute(query, [item_id]).fetchone()


def dates(database: str, item_id: uuid.UUID) -> dict[str, date]:
    with psycopg.connect(database) as admin:
        return dict(admin.execute("SELECT role, first_day FROM item_date WHERE item_id = %s", [item_id]))


def snooze(
    conn: psycopg.Connection,
    database: str,
    item_id: uuid.UUID,
    choice: str,
    when: datetime = NOW,
    day: date | None = None,
) -> follow_up.Snoozed | None:
    return follow_up.snooze(conn, USER_A, item_id, when, choice, stored(database, item_id)[2], day)


def next_reminder(conn: psycopg.Connection, item_id: uuid.UUID) -> datetime:
    return follow_up.next_reminder(conn, USER_A, item_id).astimezone(LIMA)


def test_one_hour_pauses_and_reminds_then(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, on=MON)

    snooze(conn, database, item_id, "hour", EVENING)

    assert stored(database, item_id) == (at(MON, 20), 1, 1, EVENING)
    assert next_reminder(conn, item_id) == at(MON, 20)


def test_later_is_the_next_free_time_of_today(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, on=MON)

    snooze(conn, database, item_id, "later")

    assert stored(database, item_id)[0] == at(MON, 18)
    assert next_reminder(conn, item_id) == at(MON, 18)


def test_later_is_hidden_and_refused_when_no_free_time_starts_today(
    conn: psycopg.Connection, database: str
) -> None:
    item_id = create(conn, on=MON)

    assert follow_up.snooze_choices(conn, USER_A, NOW) == ("hour", "later", "tomorrow", "date")
    assert follow_up.snooze_choices(conn, USER_A, EVENING) == ("hour", "tomorrow", "date")
    with pytest.raises(ValueError, match="later today"):
        snooze(conn, database, item_id, "later", EVENING)


@pytest.mark.parametrize(("choice", "day", "expected"), [("tomorrow", None, TUE), ("date", FRI, FRI)])
def test_tomorrow_and_another_date_wait_for_the_first_allowed_instant(
    conn: psycopg.Connection, database: str, choice: str, day: date | None, expected: date
) -> None:
    item_id = create(conn, on=MON)

    snooze(conn, database, item_id, choice, day=day)

    # A `free` item waits for the end of work.
    assert stored(database, item_id)[0] == at(expected, 18)
    assert next_reminder(conn, item_id) == at(expected, 18)


@pytest.mark.parametrize(
    ("choice", "day"), [("week", None), ("date", None), ("date", MON), ("hour", FRI), ("date", NOW)]
)
def test_a_choice_that_makes_no_sense_is_refused(
    conn: psycopg.Connection, database: str, choice: str, day: date | None
) -> None:
    item_id = create(conn, on=MON)

    with pytest.raises(ValueError):
        snooze(conn, database, item_id, choice, day=day)

    assert stored(database, item_id)[1:3] == (0, 0)


def test_n6_the_third_snooze_asks_and_no_date_moves(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, start=MON, due=FRI)
    before = dates(database, item_id)

    asked = [snooze(conn, database, item_id, "tomorrow").ask for _ in range(3)]

    assert asked == [False, False, True]
    assert dates(database, item_id) == before


def test_a_never_item_is_not_asked(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, on=MON)
    follow_up.set_on_ignore(conn, USER_A, item_id, NOW, "never")

    assert [snooze(conn, database, item_id, "hour").ask for _ in range(3)] == [False, False, False]


def test_undo_restores_the_pause_and_the_count(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, on=MON)
    snooze(conn, database, item_id, "hour", EVENING)
    second = snooze(conn, database, item_id, "tomorrow", EVENING)

    assert follow_up.undo_snooze(conn, USER_A, item_id, at(MON, 19, 5), second) is True

    assert stored(database, item_id) == (at(MON, 20), 1, 3, at(MON, 19, 5))
    assert next_reminder(conn, item_id) == at(MON, 20)


def test_a_second_tap_of_snooze_or_of_undo_writes_nothing(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, on=MON)
    snoozed = follow_up.snooze(conn, USER_A, item_id, EVENING, "hour", 0)

    assert follow_up.snooze(conn, USER_A, item_id, at(MON, 19, 1), "hour", 0) is None
    assert stored(database, item_id) == (at(MON, 20), 1, 1, EVENING)

    follow_up.undo_snooze(conn, USER_A, item_id, at(MON, 19, 2), snoozed)
    assert follow_up.undo_snooze(conn, USER_A, item_id, at(MON, 19, 3), snoozed) is None
    assert stored(database, item_id) == (None, 0, 2, at(MON, 19, 2))


def test_an_edit_between_the_button_and_the_tap_still_snoozes(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, on=MON)
    revision = stored(database, item_id)[2]
    items.edit(conn, USER_A, item_id, NOW, note="n")

    assert follow_up.snooze(conn, USER_A, item_id, EVENING, "hour", revision)


def test_a_closed_item_is_not_snoozed_and_another_users_is_not_found(
    conn: psycopg.Connection, database: str
) -> None:
    item_id = create(conn, on=MON)
    with pytest.raises(NotFound):
        follow_up.snooze(conn, USER_B, item_id, NOW, "hour", 0)
    states.done(conn, USER_A, item_id, "done", NOW)

    assert follow_up.snooze(conn, USER_A, item_id, NOW, "hour", 0) is None


def test_keep_starts_the_count_over_and_is_a_response(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, on=MON)
    for _ in range(3):
        snooze(conn, database, item_id, "hour")

    follow_up.keep(conn, USER_A, item_id, EVENING)

    assert stored(database, item_id)[1] == 0
    assert stored(database, item_id)[3] == EVENING
    assert snooze(conn, database, item_id, "hour", EVENING).ask is False


@pytest.mark.parametrize(
    ("given", "moved"),
    [
        ({"start": MON, "due": TUE}, {"start": MON, "due": FRI}),
        ({"start": MON, "on": TUE}, {"start": MON, "on": FRI}),
        ({"start": TUE}, {"start": FRI}),
    ],
)
def test_another_date_of_a_one_off_moves_its_main_date(
    conn: psycopg.Connection, database: str, given: dict[str, date], moved: dict[str, date]
) -> None:
    item_id = create(conn, **given)

    assert follow_up.reschedule(conn, USER_A, item_id, NOW, FRI) == TUE

    assert dates(database, item_id) == moved


def test_another_date_gives_an_item_without_one_its_day(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn)

    assert follow_up.reschedule(conn, USER_A, item_id, NOW, FRI) is None

    assert dates(database, item_id) == {"on": FRI}


def test_another_date_keeps_the_clock_time(conn: psycopg.Connection, database: str) -> None:
    item_id = items.create(conn, USER_A, NOW, "x", dates={"due": items.At(at(TUE, 15))}).item_id

    follow_up.reschedule(conn, USER_A, item_id, NOW, TUE + timedelta(days=3))

    with psycopg.connect(database) as admin:
        query = "SELECT at FROM item_date WHERE item_id = %s"
        assert admin.execute(query, [item_id]).fetchone() == (at(FRI, 15),)
