"""The follow-up and outbox tables, their constraints and their grants (spec-follow-up.md sections 2 and 7,
spec-delivery.md section 2; N16, the grants)."""

import uuid
from datetime import UTC, date, datetime, timedelta

import psycopg
import pytest

from brain.calendar_store import load_calendar_in
from conftest import USER_A, USER_B, connect
from seed import AT, row_id

TABLES = ("follow_up", "follow_up_attempt", "daily_check", "sent_message", "outbox")
LATER = AT + timedelta(hours=1)
DAY = date(2026, 3, 10)
OTHER = row_id(USER_A, "other item")  # no follow-up
REPEAT = {"repeat_every": 2, "repeat_unit": "day", "repeat_from": "done", "repeat_anchor": DAY}

# Each good row is added to the seeded ones. `outbox` also needs a source of its own, made by `add`.
GOOD = {
    "follow_up": {"item_id": OTHER, "created_at": AT},
    "follow_up_attempt": {
        "follow_up_id": row_id(USER_A, "follow_up"),
        "scheduled_for": LATER,
        "kind": "ask",
        "fired_at": LATER,
    },
    "daily_check": {"day": DAY},
    "sent_message": {"channel": "telegram", "provider_message_id": "2", "sent_at": AT},
    "outbox": {"kind": "check", "scheduled_for": AT},
}


def act_as(conn, user_id):
    conn.execute("SELECT set_config('app.user_id', %s, false)", [str(user_id)])


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        yield conn


@pytest.fixture
def app(seeded_database):
    with connect(seeded_database, "app") as conn:
        act_as(conn, USER_A)
        yield conn


@pytest.fixture
def ticker(seeded_database):
    with connect(seeded_database, "ticker") as conn:
        yield conn


def insert(conn, table, values):
    columns, marks = ", ".join(values), ", ".join(["%s"] * len(values))
    conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", list(values.values()))


def add(conn, table, **override):
    values = {"id": uuid.uuid4(), "user_id": USER_A, **GOOD[table], **override}
    if table == "outbox" and not {"attempt_id", "daily_check_id"} & set(override):
        values["daily_check_id"] = uuid.uuid4()
        insert(conn, "daily_check", {"id": values["daily_check_id"], "user_id": USER_A, "day": DAY})
    insert(conn, table, values)
    return values["id"]


@pytest.mark.parametrize("table", ["follow_up", "follow_up_attempt", "daily_check", "sent_message"])
def test_app_adds_a_good_row(app, table):
    add(app, table)


def test_app_does_not_queue_messages(app):
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"):
        insert(app, "outbox", {"id": uuid.uuid4(), "user_id": USER_A, **GOOD["outbox"]})


@pytest.mark.parametrize("table", ["follow_up_attempt", "daily_check", "outbox"])
def test_ticker_adds_a_good_row(ticker, table):
    add(ticker, table)


@pytest.mark.parametrize(
    "fields",
    [
        {"pace_every": 2, "pace_unit": "hour"},
        {"pace_every": 1, "pace_unit": "day", "on_ignore": "never"},
        {"on_ignore": "escalate"},
        REPEAT,
        {**REPEAT, "repeat_up_to": 3},
        {**REPEAT, "repeat_from": "date", "repeat_unit": "month"},
        {"turn_days": 7, "turn_anchor": DAY},
        {"waits_for_item_id": row_id(USER_A, "item"), "waits_since": AT},
    ],
)
def test_a_follow_up_rule_is_accepted(app, fields):
    add(app, "follow_up", **fields)


@pytest.mark.parametrize(
    "table, fields",
    [
        ("follow_up", {"item_id": row_id(USER_A, "item")}),  # a second one
        ("follow_up", {"item_id": None}),
        ("follow_up", {"item_id": row_id(USER_B, "other item")}),
        ("follow_up", {"created_at": None}),
        ("follow_up", {"pace_every": 2}),
        ("follow_up", {"pace_unit": "day"}),
        ("follow_up", {"pace_every": 0, "pace_unit": "day"}),
        ("follow_up", {"pace_every": 1, "pace_unit": "week"}),
        ("follow_up", {"on_ignore": "forget"}),
        ("follow_up", {"on_ignore": None}),
        ("follow_up", {"snooze_count": None}),
        ("follow_up", {"snooze_revision": None}),
        ("follow_up", {**REPEAT, "repeat_every": None}),
        ("follow_up", {**REPEAT, "repeat_unit": None}),
        ("follow_up", {**REPEAT, "repeat_from": None}),
        ("follow_up", {**REPEAT, "repeat_anchor": None}),
        ("follow_up", {**REPEAT, "repeat_every": 0}),
        ("follow_up", {**REPEAT, "repeat_unit": "hour"}),
        ("follow_up", {**REPEAT, "repeat_from": "today"}),
        ("follow_up", {**REPEAT, "repeat_up_to": 2}),
        ("follow_up", {**REPEAT, "repeat_from": "date", "repeat_up_to": 3}),
        ("follow_up", {"repeat_up_to": 3}),
        ("follow_up", {"turn_days": 7}),
        ("follow_up", {"turn_anchor": DAY}),
        ("follow_up", {"turn_days": 0, "turn_anchor": DAY}),
        ("follow_up", {"waits_for_item_id": OTHER}),  # itself
        ("follow_up", {"waits_for_item_id": row_id(USER_B, "item")}),
        ("follow_up_attempt", {"scheduled_for": AT}),  # that instant was fired
        ("follow_up_attempt", {"scheduled_for": None}),
        ("follow_up_attempt", {"follow_up_id": row_id(USER_B, "follow_up")}),
        ("follow_up_attempt", {"kind": "check"}),
        ("follow_up_attempt", {"fired_at": None}),
        ("follow_up_attempt", {"skipped": -1}),
        ("daily_check", {"day": date(2000, 1, 3)}),  # a second one of that day
        ("daily_check", {"day": None}),
        ("sent_message", {"channel": "sms"}),
        ("sent_message", {"provider_message_id": None}),
        ("sent_message", {"sent_at": None}),
        ("outbox", {"attempt_id": None, "daily_check_id": None}),
        ("outbox", {"attempt_id": row_id(USER_A, "follow_up_attempt")}),  # queued already
        (
            "outbox",
            {"attempt_id": row_id(USER_A, "follow_up_attempt"), "daily_check_id": row_id(USER_A, "daily_check")},
        ),
        ("outbox", {"attempt_id": row_id(USER_B, "follow_up_attempt")}),
        ("outbox", {"daily_check_id": row_id(USER_B, "daily_check")}),
        ("outbox", {"message_id": row_id(USER_B, "sent_message")}),
        ("outbox", {"kind": "late"}),
        ("outbox", {"status": "lost"}),
        ("outbox", {"scheduled_for": None}),
        ("outbox", {"skipped": -1}),
        ("outbox", {"tries": -1}),
    ],
)
def test_a_bad_row_is_refused(admin, table, fields):
    with pytest.raises(psycopg.IntegrityError):
        add(admin, table, **fields)


def test_a_source_is_queued_once(admin):
    source = row_id(USER_A, "daily_check")
    add(admin, "outbox", daily_check_id=source)

    with pytest.raises(psycopg.errors.UniqueViolation):
        add(admin, "outbox", daily_check_id=source)


@pytest.mark.parametrize("table", TABLES)
def test_app_deletes_nothing(app, table):
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"):
        app.execute(f"DELETE FROM {table}")


@pytest.mark.parametrize(
    "query",
    [
        "SELECT * FROM follow_up",
        "SELECT * FROM follow_up_attempt",
        "SELECT * FROM daily_check",
        "SELECT * FROM outbox",
        "SELECT * FROM item_date",
        "SELECT id, user_id, state, urgent FROM item",
        "SELECT id, user_id, item_id, done_on, occurrence_on, recorded_at, undone_at FROM completion",
        "SELECT id, user_id, item_id, direction FROM money",
        "SELECT user_id, channel, linked_at, blocked_at FROM user_identity",
        "SELECT id, user_id, kind, first_day, last_day, created_at FROM day_change",
        "SELECT id, user_id, first_day, last_day FROM trip",
    ],
)
def test_ticker_reads_every_users_rows(ticker, query):
    assert {row[0] for row in ticker.execute(f"SELECT user_id FROM ({query}) AS r").fetchall()} == {USER_A, USER_B}


def test_ticker_still_loads_a_calendar_with_a_day_off_and_a_trip(ticker):
    with ticker.transaction():
        ticker.execute("SELECT set_config('app.user_id', %s, true)", [str(USER_A)])
        # The seeded day off and trip are of January 2000: what has ended is not loaded.
        calendar = load_calendar_in(ticker, USER_A, datetime(2000, 1, 1, tzinfo=UTC), {})

    assert (len(calendar.day_changes), len(calendar.trips)) == (1, 1)


def test_ticker_locks_and_moves_a_follow_up(ticker):
    with ticker.transaction():
        locked = ticker.execute("SELECT id FROM follow_up FOR UPDATE SKIP LOCKED").fetchall()
        moved = ticker.execute("UPDATE follow_up SET next_fire_at = %s", [LATER]).rowcount

    assert (len(locked), moved) == (2, 2)


@pytest.mark.parametrize(
    "query",
    [
        "SELECT title FROM item",
        "SELECT external_id FROM user_identity",
        "SELECT name FROM trip",
        "SELECT note FROM day_change",
        "SELECT note FROM item",
        "SELECT note FROM completion",
        "SELECT request_key FROM completion",
        "SELECT agreed_total FROM money",
        "SELECT usual_amount FROM money",
        "SELECT * FROM person",
        "SELECT * FROM sent_message",
        "SELECT * FROM ledger_entry",
        "INSERT INTO item (id) VALUES (gen_random_uuid())",
        "UPDATE item SET state = state",
        "UPDATE item SET urgent = urgent",
        "INSERT INTO follow_up DEFAULT VALUES",
        "INSERT INTO sent_message DEFAULT VALUES",
        "UPDATE follow_up_attempt SET skipped = skipped",
        "UPDATE daily_check SET day = day",
        "UPDATE outbox SET status = status",
        "DELETE FROM item",
        *[f"DELETE FROM {table}" for table in TABLES],
    ],
)
def test_ticker_may_not(ticker, query):
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"):
        ticker.execute(query)


def test_ticker_changes_only_the_next_instant_of_a_follow_up(admin, ticker):
    columns = admin.execute(
        "SELECT attname FROM pg_attribute WHERE attrelid = 'follow_up'::regclass AND attnum > 0 AND NOT attisdropped"
        " AND attname <> 'next_fire_at'"
    ).fetchall()

    assert columns
    for (column,) in columns:
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"):
            ticker.execute(f"UPDATE follow_up SET {column} = {column}")
