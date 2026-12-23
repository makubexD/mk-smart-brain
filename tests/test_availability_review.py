"""Showing the week and reviewing a trip (spec-availability.md sections 3 and 5, V13, V14)."""

import uuid
from datetime import date, time

import psycopg
import pytest

from brain import availability, items, states
from brain.db.session import as_user
from brain.errors import NotFound
from brain.schedule import PRESET, Block
from conftest import USER_A, USER_B, connect
from seed import AT, SEEDS

# At `AT` it is 31 December 2025 for the user, who is in America/Lima.
TODAY, YESTERDAY = date(2025, 12, 31), date(2025, 12, 30)
SUN, MON, WED, FRI, SAT = (date(2026, 3, number) for number in (1, 2, 4, 6, 7))
APRIL = date(2026, 4, 1)
HOLIDAYS = {date(2026, 5, 1): "Later", date(2026, 1, 1): "Invented", YESTERDAY: "Gone"}


@pytest.fixture
def database(fresh_database):
    """Users A and B, with nothing saved."""
    with psycopg.connect(fresh_database) as admin:
        SEEDS["app_user"](admin, USER_A)
        SEEDS["app_user"](admin, USER_B)
    return fresh_database


@pytest.fixture
def conn(database):
    with connect(database, "app") as conn:
        yield conn


def item(conn, title, due=None, needs_home=None, user_id=USER_A):
    dates = {"due": items.Day(due, due)} if due else {}
    item_id = items.create(conn, user_id, AT, title, dates=dates).item_id
    if needs_home is not None:
        availability.set_needs_home(conn, user_id, AT, item_id, needs_home)
    return item_id


def trip(conn, first_day=MON, last_day=FRI, user_id=USER_A):
    return availability.add_trip(conn, user_id, AT, first_day, last_day).id


def review(conn, trip_id):
    """The titles of each list."""
    found = availability.review(conn, USER_A, AT, trip_id)
    return [sorted(entry.title for entry in part) for part in (found.paused, found.due_inside, found.continues)]


def test_the_week_of_a_new_user(conn):
    with as_user(conn, USER_A):
        availability.seed_week_in(conn, USER_A, AT)

    week = availability.week(conn, USER_A, AT, HOLIDAYS)

    assert week.blocks == (PRESET[0], PRESET[1], PRESET[2])
    assert week.days == week.trips == []
    assert week.next_holiday == (date(2026, 1, 1), "Invented")
    assert week.missing_years == []


def test_the_week_lists_what_is_not_over(conn):
    availability.set_blocks(conn, USER_A, AT, "work", [Block("work", (6,), time(10), time(12))])
    availability.add_day(conn, USER_A, AT, "off", YESTERDAY, note="past")
    later = availability.add_day(conn, USER_A, AT, "work", APRIL, note="SECRETNOTE")
    today = availability.add_day(conn, USER_A, AT, "off", YESTERDAY, TODAY)
    trip(conn, YESTERDAY, YESTERDAY)
    away = availability.add_trip(conn, USER_A, AT, MON, FRI, "SECRETNAME")
    availability.add_day(conn, USER_B, AT, "off", APRIL)
    availability.add_trip(conn, USER_B, AT, MON, FRI)

    week = availability.week(conn, USER_A, AT, HOLIDAYS)

    assert week.blocks == (Block("work", (6,), time(10), time(12)),)
    assert week.days == [
        availability.DayEntry(today.id, "off", YESTERDAY, TODAY, None),
        availability.DayEntry(later.id, "work", APRIL, APRIL, "SECRETNOTE"),
    ]
    assert week.trips == [availability.TripEntry(away.id, MON, FRI, "SECRETNAME")]
    assert "SECRET" not in repr(week)


def test_the_week_names_the_years_with_no_holidays(conn):
    week = availability.week(conn, USER_A, AT, {})

    assert week.next_holiday is None
    assert week.missing_years == [2025, 2026]


def test_each_list_of_a_review(conn):
    item(conn, "needs home", needs_home=True)
    item(conn, "does not", needs_home=False)
    item(conn, "no record")
    item(conn, "due inside", due=WED)
    item(conn, "due inside, needs home", due=FRI, needs_home=True)
    item(conn, "due after, needs home", due=SAT, needs_home=True)
    item(conn, "due before", due=SUN)
    away = trip(conn)
    confirmed = item(conn, "confirmed", due=WED)
    availability.set_needs_home(conn, USER_A, AT, confirmed, True, trip_id=away, confirm=True)

    assert review(conn, away) == [
        ["confirmed", "needs home"],
        ["due inside", "due inside, needs home"],
        ["does not", "due after, needs home", "due before", "no record"],
    ]


@pytest.mark.parametrize("first_day, last_day", [(SUN, MON), (FRI, SAT), (SUN, SAT), (WED, WED)])
def test_a_due_range_with_a_day_in_the_trip_is_due_inside(conn, first_day, last_day):
    items.create(conn, USER_A, AT, "range", dates={"due": items.Day(first_day, last_day)})

    found = availability.review(conn, USER_A, AT, trip(conn))

    assert [(entry.title, entry.due) for entry in found.due_inside] == [("range", (first_day, last_day))]


def test_v14_an_item_with_no_due_is_proposed_as_paused_again(conn):
    plain = item(conn, "plain")
    dated = item(conn, "dated", due=date(2026, 6, 1))
    first = trip(conn)
    availability.set_needs_home(conn, USER_A, AT, plain, True, trip_id=first)
    availability.set_needs_home(conn, USER_A, AT, dated, True, trip_id=first, confirm=True)

    assert review(conn, first) == [["dated", "plain"], [], []]
    assert review(conn, trip(conn, APRIL, APRIL)) == [["plain"], [], ["dated"]]


def test_an_item_added_after_the_trip_follows_its_needs_home(conn):
    away = trip(conn)

    item(conn, "later", needs_home=True)

    assert review(conn, away) == [["later"], [], []]


def test_done_dropped_and_other_users_items_are_absent(conn):
    states.done(conn, USER_A, item(conn, "done"), "k1", AT)
    states.drop(conn, USER_A, item(conn, "dropped"), AT)
    item(conn, "theirs", user_id=USER_B)

    assert review(conn, trip(conn)) == [[], [], []]


def test_titles_are_not_in_the_repr(conn):
    item(conn, "SECRETTITLE")

    found = availability.review(conn, USER_A, AT, trip(conn))

    assert found.continues and "SECRET" not in repr(found)


def test_a_trip_the_user_cannot_see_is_not_found(conn):
    theirs = trip(conn, user_id=USER_B)

    for trip_id in (theirs, uuid.uuid4()):
        with pytest.raises(NotFound):
            availability.review(conn, USER_A, AT, trip_id)
