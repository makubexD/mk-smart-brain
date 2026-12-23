"""An item's moment and whether it needs home (spec-availability.md sections 3 and 4, V13, V16)."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as StillWaiting
from datetime import UTC, date, datetime

import psycopg
import pytest

from brain import availability, items
from brain.db.session import as_user
from brain.errors import NeedsConfirmation, NotFound
from brain.schedule import ItemRules, Trip, pauses
from conftest import USER_A, USER_B, connect
from seed import AT, SEEDS

# At `AT` it is 31 December 2025 for the user, who is in America/Lima.
TODAY, YESTERDAY = date(2025, 12, 31), date(2025, 12, 30)
MON, WED, THU, FRI = (date(2026, 3, number) for number in (2, 4, 5, 6))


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


def item(conn, due=None):
    dates = {"due": items.Day(due, due)} if due else {}
    return items.create(conn, USER_A, AT, "x", dates=dates).item_id


def trip(conn, first_day=MON, last_day=FRI):
    added = availability.add_trip(conn, USER_A, AT, first_day, last_day)
    return Trip(added.id, first_day, last_day)


def rules(conn, item_id):
    return availability.item_rules(conn, USER_A, item_id)


def records(database):
    query = "SELECT moment, needs_home, confirmed_trip_id, confirmed_due FROM item_availability"
    with psycopg.connect(database) as admin:
        return admin.execute(query).fetchall()


def test_an_item_with_no_record(conn, database):
    assert rules(conn, item(conn)) == ItemRules()
    assert rules(conn, item(conn, due=WED)) == ItemRules(due=(WED, WED))
    assert records(database) == []


def test_a_due_range_is_read_whole(conn):
    item_id = items.create(conn, USER_A, AT, "x", dates={"due": items.Day(WED, FRI)}).item_id

    assert rules(conn, item_id).due == (WED, FRI)


def test_a_due_with_a_clock_time_is_the_users_day(conn):
    due = items.At(datetime(2026, 3, 5, 3, tzinfo=UTC))  # 4 March, 22:00 in Lima
    item_id = items.create(conn, USER_A, AT, "x", dates={"due": due}).item_id

    assert rules(conn, item_id).due == (WED, WED)


def test_only_the_due_role_counts(conn):
    item_id = items.create(conn, USER_A, AT, "x", dates={"on": items.Day(WED, WED)}).item_id

    assert rules(conn, item_id).due is None


@pytest.mark.parametrize("moment", ["free", "work", "office", "any"])
def test_a_moment_is_set_and_cleared(conn, moment):
    item_id = item(conn)

    availability.set_moment(conn, USER_A, AT, item_id, moment)
    assert rules(conn, item_id).moment == moment

    availability.set_moment(conn, USER_A, AT, item_id, None)
    assert rules(conn, item_id).moment is None


def test_one_field_never_changes_the_other(conn, database):
    item_id = item(conn)

    availability.set_moment(conn, USER_A, AT, item_id, "work")
    availability.set_needs_home(conn, USER_A, AT, item_id, True)
    availability.set_moment(conn, USER_A, AT, item_id, "office")

    assert records(database) == [("office", True, None, None)]

    availability.set_needs_home(conn, USER_A, AT, item_id, False)

    assert records(database) == [("office", False, None, None)]


def test_v16_another_users_item_is_not_found(conn, database):
    item_id = item(conn)

    with pytest.raises(NotFound):
        availability.set_moment(conn, USER_B, AT, item_id, "work")
    with pytest.raises(NotFound):
        availability.set_needs_home(conn, USER_B, AT, item_id, True)
    with pytest.raises(NotFound):
        availability.item_rules(conn, USER_B, item_id)
    with pytest.raises(NotFound):
        availability.item_rules(conn, USER_A, uuid.uuid4())

    assert records(database) == []


def test_v13_needs_home_alone_never_pauses_an_item_with_a_due(conn):
    item_id = item(conn, due=WED)
    availability.set_needs_home(conn, USER_A, AT, item_id, True)  # from an earlier trip

    away = trip(conn)
    assert not pauses(away, rules(conn, item_id))

    with pytest.raises(NeedsConfirmation) as asked:
        availability.set_needs_home(conn, USER_A, AT, item_id, True, trip_id=away.id)
    assert asked.value.due == (WED, WED)
    assert not pauses(away, rules(conn, item_id))

    availability.set_needs_home(conn, USER_A, AT, item_id, True, trip_id=away.id, confirm=True)

    assert rules(conn, item_id) == ItemRules(None, True, (WED, WED), away.id, WED)
    assert pauses(away, rules(conn, item_id))


def test_without_a_trip_an_item_with_a_due_is_never_confirmed(conn):
    item_id = item(conn, due=WED)
    availability.set_needs_home(conn, USER_A, AT, item_id, True)

    away = trip(conn)

    assert rules(conn, item_id).confirmed_trip_id is None
    assert not pauses(away, rules(conn, item_id))


def test_an_item_with_no_due_needs_no_confirmation(conn, database):
    item_id = item(conn)
    away = trip(conn)

    availability.set_needs_home(conn, USER_A, AT, item_id, True, trip_id=away.id)

    assert records(database) == [(None, True, None, None)]
    assert pauses(away, rules(conn, item_id))


@pytest.mark.parametrize("value, with_trip", [(True, False), (False, False), (None, False), (False, True)])
def test_every_other_write_clears_the_confirmation(conn, database, value, with_trip):
    item_id = item(conn, due=WED)
    away = trip(conn)
    availability.set_needs_home(conn, USER_A, AT, item_id, True, trip_id=away.id, confirm=True)

    availability.set_needs_home(conn, USER_A, AT, item_id, value, trip_id=away.id if with_trip else None)

    assert records(database) == [(None, value, None, None)]


def test_the_confirmed_trip_removed_and_added_again_asks_again(conn):
    item_id = item(conn, due=WED)
    away = trip(conn)
    availability.set_needs_home(conn, USER_A, AT, item_id, True, trip_id=away.id, confirm=True)

    availability.remove_trip(conn, USER_A, AT, away.id)

    assert not pauses(trip(conn), rules(conn, item_id))


def test_a_new_due_day_asks_again(conn):
    item_id = item(conn, due=WED)
    away = trip(conn)
    availability.set_needs_home(conn, USER_A, AT, item_id, True, trip_id=away.id, confirm=True)

    items.set_date(conn, USER_A, item_id, AT, "due", items.Day(THU, THU))

    assert not pauses(away, rules(conn, item_id))


def test_a_trip_that_ended_is_refused(conn, database):
    item_id = item(conn)
    ended, ending = trip(conn, YESTERDAY, YESTERDAY), trip(conn, YESTERDAY, TODAY)

    with pytest.raises(ValueError, match="ended"):
        availability.set_needs_home(conn, USER_A, AT, item_id, True, trip_id=ended.id)
    assert records(database) == []

    availability.set_needs_home(conn, USER_A, AT, item_id, True, trip_id=ending.id)


def test_another_users_trip_is_not_found(conn, database):
    item_id = item(conn)
    theirs = availability.add_trip(conn, USER_B, AT, MON, FRI)

    with pytest.raises(NotFound):
        availability.set_needs_home(conn, USER_A, AT, item_id, True, trip_id=theirs.id)

    assert records(database) == []


def test_a_tap_on_a_trip_being_removed_waits_and_finds_none(conn: psycopg.Connection, database: str) -> None:
    item_id = item(conn)
    away = trip(conn)

    with connect(database, "app") as other, ThreadPoolExecutor(1) as pool:
        with as_user(conn, USER_A):
            availability.remove_trip_in(conn, USER_A, AT, away.id)
            waiting = pool.submit(availability.set_needs_home, other, USER_A, AT, item_id, True, trip_id=away.id)
            with pytest.raises(StillWaiting):
                waiting.result(timeout=0.5)
            # The waiting tap holds no item lock yet: taken in the other order, the two would deadlock here.
            availability.set_moment_in(conn, USER_A, AT, item_id, "any")
        with pytest.raises(NotFound):
            waiting.result(timeout=10)

    assert records(database) == [("any", None, None, None)]


@pytest.mark.parametrize(
    "call",
    [
        lambda c, i: availability.set_moment(c, USER_A, AT, i, "night"),
        lambda c, i: availability.set_moment(c, USER_A, AT, i, ""),
        lambda c, i: availability.set_needs_home(c, USER_A, AT, i, 1),
        lambda c, i: availability.set_needs_home(c, USER_A, AT, i, "yes"),
        lambda c, i: availability.set_needs_home(c, USER_A, AT, i, True, confirm=True),
    ],
    ids=["unknown moment", "blank moment", "a number", "a text", "confirm with no trip"],
)
def test_bad_values_write_nothing(conn, database, call):
    item_id = item(conn)

    with pytest.raises(ValueError):
        call(conn, item_id)

    assert records(database) == []
