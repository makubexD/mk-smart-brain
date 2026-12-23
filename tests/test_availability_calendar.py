"""Loading a user's calendar, and the rules over what the operations saved (spec-availability.md, V10-V15, V19)."""

import logging
import uuid
from collections.abc import Iterator, Mapping
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import psycopg
import pytest

from brain import accounts, availability, calendar_store, items, settings
from brain.db.session import as_user
from brain.errors import NeedsConfirmation
from brain.schedule import PRESET, Block, Calendar, DayChange, ItemRules, Trip
from conftest import USER_A, USER_B, connect
from seed import AT, SEEDS

# At `AT` it is 31 December 2025 for the user, who is in America/Lima.
LIMA = ZoneInfo("America/Lima")
MADRID = ZoneInfo("Europe/Madrid")
MON, WED, FRI, SAT = (date(2026, 3, number) for number in (2, 4, 6, 7))
NEXT_MON, NEXT_WED, NEXT_FRI = (date(2026, 3, number) for number in (9, 11, 13))
HOLIDAYS = {date(2025, 12, 25): "Invented", date(2026, 1, 1): "Invented"}
EVERY_DAY = (1, 2, 3, 4, 5, 6, 7)


@pytest.fixture
def database(fresh_database: str) -> str:
    """Users A and B, each with the preset week."""
    with psycopg.connect(fresh_database) as admin:
        SEEDS["app_user"](admin, USER_A)
        SEEDS["app_user"](admin, USER_B)
    with connect(fresh_database, "app") as conn:
        for user_id in (USER_A, USER_B):
            with as_user(conn, user_id):
                availability.seed_week_in(conn, user_id, AT)
    return fresh_database


@pytest.fixture
def conn(database: str) -> Iterator[psycopg.Connection]:
    with connect(database, "app") as conn:
        yield conn


def local(day: date, hour: int, minute: int = 0, zone: ZoneInfo = LIMA) -> datetime:
    return datetime.combine(day, time(hour, minute), zone)


def load(conn: psycopg.Connection, user_id: uuid.UUID = USER_A, holidays: Mapping[date, str] = HOLIDAYS) -> Calendar:
    return availability.load_calendar(conn, user_id, AT, holidays)


def item(conn: psycopg.Connection, **dates: date) -> uuid.UUID:
    days = {role: items.Day(day, day) for role, day in dates.items()}
    return items.create(conn, USER_A, AT, "x", dates=days).item_id


def allowed(conn: psycopg.Connection, item_id: uuid.UUID, instant: datetime) -> bool:
    rules = availability.item_rules(conn, USER_A, item_id)
    return load(conn).is_allowed(rules, instant, urgent=False)


@pytest.mark.parametrize("role", ["app", "ticker"])
def test_v19_each_user_loads_only_their_own(conn: psycopg.Connection, database: str, role: str) -> None:
    accounts.set_timezone(conn, USER_B, "Europe/Madrid", AT)
    sleep = Block("sleep", EVERY_DAY, time(23), time(7))
    availability.set_blocks(conn, USER_B, AT, "sleep", [sleep])
    availability.set_blocks(conn, USER_B, AT, "lunch", [])
    mine = availability.add_day(conn, USER_A, AT, "off", MON).id
    theirs = availability.add_day(conn, USER_B, AT, "work", SAT).id
    my_trip = availability.add_trip(conn, USER_A, AT, MON, FRI).id
    their_trip = availability.add_trip(conn, USER_B, AT, NEXT_MON, NEXT_FRI).id
    settings.registry.set_value(conn, USER_B, "lunch_is_personal", True, AT)
    settings.registry.set_value(conn, USER_B, "urgent_at_lunch", False, AT)

    with connect(database, role) as reader:
        a, b = load(reader), load(reader, USER_B)

    assert (a.zone, a.blocks) == (LIMA, PRESET)
    assert a.day_changes == (DayChange("off", MON, MON, AT, mine),)
    assert a.trips == (Trip(my_trip, MON, FRI),)
    assert (a.lunch_is_personal, a.urgent_at_lunch) == (False, True)
    assert a.holidays == HOLIDAYS

    assert (b.zone, b.blocks) == (MADRID, (sleep, PRESET[1]))
    assert b.day_changes == (DayChange("work", SAT, SAT, AT, theirs),)
    assert b.trips == (Trip(their_trip, NEXT_MON, NEXT_FRI),)
    assert (b.lunch_is_personal, b.urgent_at_lunch) == (True, False)


def test_v10_edited_sleep(conn: psycopg.Connection) -> None:
    availability.set_blocks(conn, USER_A, AT, "sleep", [Block("sleep", EVERY_DAY, time(23), time(7))])

    calendar = load(conn)

    assert calendar.is_allowed(ItemRules(), local(WED, 22, 30), urgent=False)
    assert calendar.is_allowed(ItemRules(), local(WED, 7, 30), urgent=False)
    assert calendar.is_asleep(local(WED, 23))


def test_v11_the_same_hours_in_a_new_zone(conn: psycopg.Connection) -> None:
    accounts.set_timezone(conn, USER_A, "Europe/Madrid", AT)

    calendar = load(conn)

    assert calendar.is_asleep(local(SAT, 8, 59, MADRID))
    assert not calendar.is_asleep(local(SAT, 9, zone=MADRID))
    assert calendar.is_asleep(local(FRI, 16))  # 22:00 in Madrid, the afternoon in Lima


def test_v12_a_trip_pauses_until_the_day_after(conn: psycopg.Connection) -> None:
    item_id = item(conn)
    availability.add_trip(conn, USER_A, AT, MON, FRI)
    availability.set_needs_home(conn, USER_A, AT, item_id, True)

    assert not allowed(conn, item_id, local(WED, 19))
    assert allowed(conn, item_id, local(SAT, 11))


def test_v13_an_item_with_a_due_is_paused_only_by_a_confirmed_tap(conn: psycopg.Connection) -> None:
    item_id = item(conn, due=WED)
    trip_id = availability.add_trip(conn, USER_A, AT, MON, FRI).id
    assert allowed(conn, item_id, local(WED, 19))

    with pytest.raises(NeedsConfirmation):
        availability.set_needs_home(conn, USER_A, AT, item_id, True, trip_id=trip_id)
    assert allowed(conn, item_id, local(WED, 19))

    availability.set_needs_home(conn, USER_A, AT, item_id, True, trip_id=trip_id, confirm=True)
    assert not allowed(conn, item_id, local(WED, 19))


def test_v14_the_next_trip_pauses_again_only_with_no_due(conn: psycopg.Connection) -> None:
    plain, dated = item(conn), item(conn, due=WED)
    first = availability.add_trip(conn, USER_A, AT, MON, FRI).id
    availability.set_needs_home(conn, USER_A, AT, plain, True, trip_id=first)
    availability.set_needs_home(conn, USER_A, AT, dated, True, trip_id=first, confirm=True)

    availability.add_trip(conn, USER_A, AT, NEXT_MON, NEXT_FRI)

    assert not allowed(conn, plain, local(NEXT_WED, 19))
    assert allowed(conn, dated, local(NEXT_WED, 19))


@pytest.mark.parametrize(
    "key, value, urgent, expected",
    [("lunch_is_personal", True, False, True), ("urgent_at_lunch", False, True, False)],
)
def test_a_changed_setting_is_seen(
    conn: psycopg.Connection, key: str, value: bool, urgent: bool, expected: bool
) -> None:
    before = load(conn).is_allowed(ItemRules(), local(WED, 13, 30), urgent)

    settings.registry.set_value(conn, USER_A, key, value, AT)

    assert before is not expected
    assert load(conn).is_allowed(ItemRules(), local(WED, 13, 30), urgent) is expected


@pytest.mark.parametrize(
    "years, missing",
    [((2025, 2026), []), ((2025,), [2026]), ((2026,), [2025]), ((), [2025, 2026])],
    ids=["both", "no next year", "no current year", "neither"],
)
def test_v15_a_missing_year_is_logged(
    conn: psycopg.Connection, caplog: pytest.LogCaptureFixture, years: tuple[int, ...], missing: list[int]
) -> None:
    # The years are those of the user's day: in UTC it is already 2026.
    holidays = {date(year, 1, 1): "Invented" for year in years}
    calendar_store.forget_missing_years()

    with caplog.at_level(logging.WARNING, logger="brain.calendar_store"):
        load(conn, holidays=holidays)
        load(conn, holidays=holidays)  # once per process

    assert [record.args for record in caplog.records] == [(year,) for year in missing]
    assert all(record.levelno == logging.WARNING for record in caplog.records)


def test_what_ended_before_yesterday_is_not_loaded(conn: psycopg.Connection) -> None:
    # The user's today is 31 December 2025.
    today = date(2025, 12, 31)
    yesterday, before = today - timedelta(days=1), today - timedelta(days=2)
    for day in (before, yesterday):
        availability.add_day(conn, USER_A, AT, "off", day)
        availability.add_trip(conn, USER_A, AT, day, day)

    calendar = load(conn)

    assert [change.first_day for change in calendar.day_changes] == [yesterday]
    assert [trip.first_day for trip in calendar.trips] == [yesterday]


# A working Wednesday at work, at lunch, in the evening and in sleep, then a Saturday.
TIMES = (local(WED, 10), local(WED, 13, 30), local(WED, 19), local(WED, 23), local(SAT, 11))
ANSWERS = {
    "office": [False, True, False, False, False],
    "free": [False, False, True, False, True],
    "work": [True, True, False, False, False],
}


@pytest.mark.parametrize(
    "moment, stored, dates",
    [
        ("office", "office", {}),  # 1: call a clinic
        ("free", None, {}),  # 2: company invoices
        ("free", None, {"start": MON}),  # 5: a suitcase, with a trip saved
        ("free", None, {}),  # 11: fix a lamp
        ("work", "work", {}),  # 13: work objectives
        ("free", None, {}),  # 15: pet care
    ],
    ids=["1", "2", "5", "11", "13", "15"],
)
def test_the_roadmaps_examples_are_answered_by_their_moment(
    conn: psycopg.Connection, moment: str, stored: str | None, dates: dict[str, date]
) -> None:
    item_id = item(conn, **dates)
    if stored:
        availability.set_moment(conn, USER_A, AT, item_id, stored)
    if dates:
        availability.add_trip(conn, USER_A, AT, MON, FRI)

    assert [allowed(conn, item_id, instant) for instant in TIMES] == ANSWERS[moment]
