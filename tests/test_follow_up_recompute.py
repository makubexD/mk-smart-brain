"""When a new or changed item reminds next, as stored (spec-follow-up.md sections 3 and 4)."""

import uuid
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import psycopg
import pytest

from brain import availability, follow_up_store, items, settings
from brain.db.session import as_user
from conftest import USER_A, USER_B, connect
from seed import SEEDS

LIMA = ZoneInfo("America/Lima")
# Monday 2 March 2026.
MON, TUE, WED, FRI = (date(2026, 3, number) for number in (2, 3, 4, 6))


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), LIMA)


NOW = at(MON, 10)
LATER = at(MON, 11)


@pytest.fixture(autouse=True)
def no_holidays(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(follow_up_store, "_holidays", lambda: {})


@pytest.fixture
def database(fresh_database: str) -> str:
    """Users A and B, each with the preset week."""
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


def create(conn: psycopg.Connection, user_id: uuid.UUID = USER_A, on: date | None = TUE, **fields) -> uuid.UUID:
    dates = {"on": items.Day(on, on)} if on else {}
    return items.create(conn, user_id, NOW, "x", dates=dates, **fields).item_id


def stored(database: str, item_id: uuid.UUID) -> list[tuple]:
    """The item's `(next_fire_at, last_response_at)` rows."""
    with psycopg.connect(database) as admin:
        query = "SELECT next_fire_at, last_response_at FROM follow_up WHERE item_id = %s"
        return admin.execute(query, [item_id]).fetchall()


def test_a_new_item_has_its_row_and_next_instant(conn: psycopg.Connection, database: str) -> None:
    assert stored(database, create(conn)) == [(at(TUE, 18), None)]


def test_the_same_message_twice_keeps_one_row_and_no_response(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, source_key="c:1:0")

    again = items.create(conn, USER_A, LATER, "x", source_key="c:1:0")

    assert (again.item_id, again.new) == (item_id, False)
    assert stored(database, item_id) == [(at(TUE, 18), None)]


def test_a_date_edit_moves_it_and_is_a_response(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn)

    items.set_date(conn, USER_A, item_id, LATER, "on", items.Day(WED, WED))

    assert stored(database, item_id) == [(at(WED, 18), LATER)]


def test_set_moment_moves_it(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn)

    availability.set_moment(conn, USER_A, LATER, item_id, "work")

    assert stored(database, item_id) == [(at(TUE, 9), LATER)]


def test_another_users_row_is_untouched(conn: psycopg.Connection, database: str) -> None:
    mine, theirs = create(conn), create(conn, USER_B)

    items.edit(conn, USER_A, mine, LATER, urgent=True)

    assert stored(database, theirs) == [(at(TUE, 18), None)]


def test_recompute_writes_every_open_item(conn: psycopg.Connection, database: str) -> None:
    first, second = create(conn), create(conn, on=FRI)
    with psycopg.connect(database) as admin:
        admin.execute("UPDATE follow_up SET next_fire_at = NULL")

    with as_user(conn, USER_A):
        follow_up_store.recompute_in(conn, USER_A, NOW)

    assert stored(database, first) == [(at(TUE, 18), None)]
    assert stored(database, second) == [(at(FRI, 18), None)]


def test_recompute_adds_the_items_that_wait_for_the_given_one(conn: psycopg.Connection, database: str) -> None:
    awaited, waiter = create(conn), create(conn)
    with psycopg.connect(database) as admin:
        admin.execute(
            "UPDATE follow_up SET waits_for_item_id = %s, waits_since = %s WHERE item_id = %s", [awaited, NOW, waiter]
        )

    with as_user(conn, USER_A):
        follow_up_store.recompute_in(conn, USER_A, NOW, [awaited])

    assert stored(database, waiter) == [(None, None)]


def test_the_stored_settings_and_attempts_are_read(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn, on=MON)
    with psycopg.connect(database) as admin:
        follow_up_id = admin.execute("SELECT id FROM follow_up WHERE item_id = %s", [item_id]).fetchone()[0]
        admin.execute(
            "INSERT INTO follow_up_attempt (id, user_id, follow_up_id, scheduled_for, kind, fired_at)"
            " VALUES (%s, %s, %s, %s, 'reminder', %s)",
            [uuid.uuid4(), USER_A, follow_up_id, at(MON, 18), at(MON, 18)],
        )

    with as_user(conn, USER_A):
        follow_up_store.recompute_in(conn, USER_A, at(MON, 18) + timedelta(minutes=1), [item_id])
        facts = follow_up_store.facts_in(conn, USER_A, item_id)

    assert [(attempt.kind, attempt.delivered_at) for attempt in facts.attempts] == [("reminder", None)]
    assert stored(database, item_id) == [(at(TUE, 18), None)]


def test_an_item_with_no_row_is_left_alone(conn: psycopg.Connection, database: str) -> None:
    item_id = create(conn)
    with psycopg.connect(database) as admin:
        admin.execute("DELETE FROM follow_up WHERE item_id = %s", [item_id])

    items.edit(conn, USER_A, item_id, LATER, urgent=True)

    assert stored(database, item_id) == []


def test_a_pacing_setting_has_an_upper_limit(conn: psycopg.Connection) -> None:
    with pytest.raises(ValueError):
        settings.registry.set_value(conn, USER_A, "due_lead_days", 1_000_000, NOW)
