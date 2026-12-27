"""Days off, work days and trips (spec-availability.md sections 3 and 5)."""

import uuid
from datetime import date, datetime, timedelta

import psycopg
import pytest

from brain import availability
from brain.db.session import as_user
from brain.errors import NotFound
from conftest import USER_A, USER_B, connect
from seed import AT, SEEDS

MON, TUE, THU, FRI = (date(2026, 3, number) for number in (2, 3, 5, 6))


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


def rows(database, query, params=()):
    with psycopg.connect(database) as admin:
        return admin.execute(query, params).fetchall()


def changes(database):
    """In the order added: of those over one day, the last one wins."""
    return rows(database, "SELECT kind, first_day, last_day, note FROM day_change ORDER BY created_at, first_day")


def trips(database):
    return rows(database, "SELECT first_day, last_day, name FROM trip ORDER BY first_day")


def test_one_day_and_a_range(conn, database):
    one = availability.add_day(conn, USER_A, AT, "off", MON)
    many = availability.add_day(conn, USER_A, AT, "work", THU, FRI, "  cierre ")

    assert one.new and many.new
    assert changes(database) == [("off", MON, MON, None), ("work", THU, FRI, "cierre")]


def test_a_trip_with_and_without_a_name(conn, database):
    availability.add_trip(conn, USER_A, AT, MON, TUE)
    availability.add_trip(conn, USER_A, AT, THU, FRI, " Cusco ")

    assert trips(database) == [(MON, TUE, None), (THU, FRI, "Cusco")]


def test_the_same_day_change_twice(conn, database):
    first = availability.add_day(conn, USER_A, AT, "off", MON, note="primero")

    again = availability.add_day(conn, USER_A, AT + timedelta(minutes=1), "off", MON, MON, "segundo")

    assert again == availability.Added(first.id, False)
    assert changes(database) == [("off", MON, MON, "primero")]


def test_the_same_trip_twice(conn, database):
    first = availability.add_trip(conn, USER_A, AT, MON, TUE, "Cusco")

    assert availability.add_trip(conn, USER_A, AT, MON, TUE) == availability.Added(first.id, False)
    assert trips(database) == [(MON, TUE, "Cusco")]


def test_the_last_of_off_work_off_counts(conn, database):
    added = [availability.add_day(conn, USER_A, AT, kind, MON) for kind in ("off", "work", "off")]

    assert [change.new for change in added] == [True, True, True]
    assert [row[0] for row in changes(database)] == ["off", "work", "off"]


def test_changes_at_one_instant_count_in_the_order_added(conn, database):
    availability.add_day(conn, USER_A, AT, "off", MON, FRI)
    availability.add_day(conn, USER_A, AT, "work", THU)
    availability.add_day(conn, USER_A, AT - timedelta(days=1), "off", THU)

    instants = [row[0] for row in rows(database, "SELECT created_at FROM day_change ORDER BY created_at")]

    assert instants == [AT, AT + timedelta(microseconds=1), AT + timedelta(microseconds=2)]


def test_a_newer_change_inside_a_range_makes_the_range_new_again(conn, database):
    availability.add_day(conn, USER_A, AT, "off", MON, FRI)
    availability.add_day(conn, USER_A, AT, "work", THU)

    assert availability.add_day(conn, USER_A, AT, "off", MON, FRI).new


def test_a_change_of_other_days_is_no_reason_to_add_again(conn):
    availability.add_day(conn, USER_A, AT, "off", MON)
    availability.add_day(conn, USER_A, AT, "work", THU)

    assert not availability.add_day(conn, USER_A, AT, "off", MON).new


def test_users_do_not_share_changes(conn):
    availability.add_day(conn, USER_A, AT, "off", MON)
    availability.add_trip(conn, USER_A, AT, MON, TUE)

    assert availability.add_day(conn, USER_B, AT, "off", MON).new
    assert availability.add_trip(conn, USER_B, AT, MON, TUE).new


@pytest.mark.parametrize(
    "kind, first_day, last_day",
    [
        ("leave", MON, None),
        ("off", TUE, MON),
        ("off", datetime(2026, 3, 2), None),
        ("off", MON, datetime(2026, 3, 3)),
        ("off", None, None),
        ("off", "2026-03-02", None),
    ],
)
def test_a_bad_day_change_writes_nothing(conn, database, kind, first_day, last_day):
    with pytest.raises(ValueError):
        availability.add_day(conn, USER_A, AT, kind, first_day, last_day)

    assert changes(database) == []


@pytest.mark.parametrize(
    "first_day, last_day", [(TUE, MON), (datetime(2026, 3, 2), TUE), (MON, datetime(2026, 3, 3)), (MON, None)]
)
def test_a_bad_trip_writes_nothing(conn, database, first_day, last_day):
    trip = availability.add_trip(conn, USER_A, AT, THU, FRI)

    with pytest.raises(ValueError):
        availability.add_trip(conn, USER_A, AT, first_day, last_day)
    with pytest.raises(ValueError):
        availability.edit_trip(conn, USER_A, AT, trip.id, first_day, last_day)

    assert trips(database) == [(THU, FRI, None)]


def test_a_trip_is_edited_as_a_whole(conn, database):
    trip = availability.add_trip(conn, USER_A, AT, MON, TUE, "Cusco")

    availability.edit_trip(conn, USER_A, AT, trip.id, THU, FRI)

    assert trips(database) == [(THU, FRI, None)]


def test_a_day_change_and_a_trip_are_removed_once(conn, database):
    change = availability.add_day(conn, USER_A, AT, "off", MON)
    trip = availability.add_trip(conn, USER_A, AT, MON, TUE)

    assert availability.remove_day(conn, USER_A, AT, change.id)
    assert availability.remove_trip(conn, USER_A, AT, trip.id)
    assert not availability.remove_day(conn, USER_A, AT, change.id)
    assert not availability.remove_trip(conn, USER_A, AT, trip.id)
    assert changes(database) == trips(database) == []


def test_another_users_trip_or_day_is_not_found_and_stays(conn, database):
    change = availability.add_day(conn, USER_A, AT, "off", MON)
    trip = availability.add_trip(conn, USER_A, AT, MON, TUE)

    assert not availability.remove_day(conn, USER_B, AT, change.id)
    assert not availability.remove_trip(conn, USER_B, AT, trip.id)
    with pytest.raises(NotFound):
        availability.edit_trip(conn, USER_B, AT, trip.id, THU, FRI)
    with pytest.raises(NotFound):
        availability.edit_trip(conn, USER_A, AT, uuid.uuid4(), THU, FRI)

    assert changes(database) == [("off", MON, MON, None)]
    assert trips(database) == [(MON, TUE, None)]


def move(conn, trip_id, first_day, last_day, at=AT):
    with as_user(conn, USER_A):
        availability.move_trip_in(conn, USER_A, at, trip_id, first_day, last_day)


def test_a_moved_trip_keeps_its_name(conn, database):
    trip = availability.add_trip(conn, USER_A, AT, MON, TUE, "Cusco")

    move(conn, trip.id, THU, FRI)

    assert trips(database) == [(THU, FRI, "Cusco")]


def test_a_trip_is_not_moved_onto_the_days_of_another(conn, database):
    trip = availability.add_trip(conn, USER_A, AT, MON, TUE)
    availability.add_trip(conn, USER_A, AT, THU, FRI)

    with pytest.raises(ValueError, match="another trip"):
        move(conn, trip.id, THU, FRI)

    assert trips(database) == [(MON, TUE, None), (THU, FRI, None)]


def test_a_trip_that_is_over_is_not_found(conn, database):
    trip = availability.add_trip(conn, USER_A, AT, MON, TUE)

    with pytest.raises(NotFound):
        move(conn, trip.id, THU, FRI, at=AT.replace(month=3, day=5))


def test_a_trip_is_not_moved_to_past_days(conn, database):
    trip = availability.add_trip(conn, USER_A, AT, THU, FRI)

    with pytest.raises(ValueError, match="over"):
        move(conn, trip.id, MON, TUE, at=AT.replace(month=3, day=5))

    assert trips(database) == [(THU, FRI, None)]
