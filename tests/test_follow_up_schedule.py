"""A change of the schedule moves the next reminder of every open item (spec-follow-up.md, N14)."""

import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as StillWaiting
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import psycopg
import pytest

from brain import accounts, availability, follow_up_store, items, schedule, settings
from brain.db.session import as_user
from conftest import USER_A, connect
from seed import SEEDS

LIMA = ZoneInfo("America/Lima")
# Monday 2 March 2026.
MON, TUE, WED, THU, FRI = (date(2026, 3, number) for number in (2, 3, 4, 5, 6))
NEXT_MON, NEXT_WED = date(2026, 3, 9), date(2026, 3, 4)


def at(day: date, hour: int, minute: int = 0, zone: ZoneInfo = LIMA) -> datetime:
    return datetime.combine(day, time(hour, minute), zone)


NOW = at(MON, 10)
FIRST_REMINDER = at(TUE, 18)


@pytest.fixture(autouse=True)
def no_holidays(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(follow_up_store, "_holidays", dict)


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


def create(conn: psycopg.Connection, on: date | None = TUE, due: date | None = None, **fields) -> uuid.UUID:
    dates = {role: items.Day(day, day) for role, day in (("on", on), ("due", due)) if day}
    return items.create(conn, USER_A, NOW, "x", dates=dates, **fields).item_id


def run(database: str, query: str, params: list) -> list[tuple]:
    with psycopg.connect(database) as admin:
        cursor = admin.execute(query, params)
        return cursor.fetchall() if cursor.description else []


def next_fire(database: str, item_id: uuid.UUID) -> datetime | None:
    return run(database, "SELECT next_fire_at FROM follow_up WHERE item_id = %s", [item_id])[0][0]


def forget(database: str, item_id: uuid.UUID) -> None:
    run(database, "UPDATE follow_up SET next_fire_at = NULL WHERE item_id = %s", [item_id])


def test_a_change_of_sleep_moves_it(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn)

    late = schedule.Block("sleep", (1, 2, 3, 4, 5, 6, 7), time(22), time(20))
    availability.set_blocks(conn, USER_A, NOW, "sleep", [late])

    assert next_fire(database, item_id) == at(TUE, 20)


def test_a_day_off_added_and_removed_moves_it(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn)

    day_off = availability.add_day(conn, USER_A, NOW, "off", TUE)
    assert next_fire(database, item_id) == at(TUE, 9)

    availability.remove_day(conn, USER_A, NOW, day_off.id)
    assert next_fire(database, item_id) == FIRST_REMINDER


def test_a_trip_added_edited_and_removed_moves_it(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn)
    availability.set_needs_home(conn, USER_A, NOW, item_id, True)

    away = availability.add_trip(conn, USER_A, NOW, TUE, TUE)
    assert next_fire(database, item_id) == at(WED, 18)

    availability.edit_trip(conn, USER_A, NOW, away.id, TUE, WED)
    assert next_fire(database, item_id) == at(THU, 18)

    availability.remove_trip(conn, USER_A, NOW, away.id)
    assert next_fire(database, item_id) == FIRST_REMINDER


def test_a_change_of_zone_moves_it(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn)

    accounts.set_timezone(conn, USER_A, "Europe/Madrid", NOW)

    assert next_fire(database, item_id) == at(TUE, 18, zone=ZoneInfo("Europe/Madrid"))


def test_a_needs_home_tap_on_a_trip_locks_and_moves_only_its_item(conn: psycopg.Connection, database: str) -> None:
    tapped, other = create(conn), create(conn)
    away = availability.add_trip(conn, USER_A, NOW, TUE, TUE)
    forget(database, other)

    availability.set_needs_home(conn, USER_A, NOW, tapped, True, trip_id=away.id)

    assert next_fire(database, tapped) == at(WED, 18)
    assert next_fire(database, other) is None


@pytest.mark.parametrize(
    "key, value, urgent, expected",
    [("lunch_is_personal", True, False, at(TUE, 13)), ("urgent_at_lunch", False, True, FIRST_REMINDER)],
)
def test_a_lunch_setting_moves_it(
    conn: psycopg.Connection, database: str, key: str, value: bool, urgent: bool, expected: datetime
) -> None:
    item_id = create(conn, urgent=urgent)

    settings.registry.set_value(conn, USER_A, key, value, NOW)

    assert next_fire(database, item_id) == expected


def test_the_due_lead_moves_it_and_a_reset_moves_it_back(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, on=None, due=FRI)

    settings.registry.set_value(conn, USER_A, "due_lead_days", 1, NOW)
    assert next_fire(database, item_id) == at(THU, 18)

    settings.registry.reset(conn, USER_A, "due_lead_days", NOW)
    assert next_fire(database, item_id) == FIRST_REMINDER


def test_the_undated_pace_moves_it(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, on=None)
    assert next_fire(database, item_id) == at(NEXT_MON, 18)

    settings.registry.set_value(conn, USER_A, "undated_every_days", 2, NOW)

    assert next_fire(database, item_id) == at(NEXT_WED, 18)


@pytest.mark.parametrize(
    "key, value",
    [
        ("due_lead_days", 2),
        ("undated_every_days", 2),
        ("ask_after_days", 2),
        ("ask_again_days", 2),
        ("escalate_after_days", 2),
        ("escalate_every_hours", 2),
        ("snooze_short_minutes", 2),
        ("snooze_limit", 2),
        ("quiet_after_save_minutes", 2),
        ("morning_check", False),
    ],
)
def test_every_follow_up_setting_recomputes(
    conn: psycopg.Connection, database: str, key: str, value: int | bool
) -> None:
    item_id = create(conn)
    forget(database, item_id)

    settings.registry.set_value(conn, USER_A, key, value, NOW)

    assert next_fire(database, item_id) == FIRST_REMINDER


@pytest.mark.parametrize(
    "change",
    [
        lambda c: accounts.set_timezone(c, USER_A, "Europe/Madrid", NOW),
        lambda c: settings.registry.set_value(c, USER_A, "lunch_is_personal", True, NOW),
    ],
    ids=["zone", "setting"],
)
def test_two_changes_of_one_user_take_turns(
    conn: psycopg.Connection, database: str, change: Callable[[psycopg.Connection], None]
) -> None:
    with connect(database, "app") as other, ThreadPoolExecutor(1) as pool:
        with as_user(conn, USER_A):
            availability.add_day_in(conn, USER_A, NOW, "off", TUE)
            waiting = pool.submit(change, other)
            with pytest.raises(StillWaiting):
                waiting.result(timeout=0.5)
        waiting.result(timeout=10)
