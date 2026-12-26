"""The availability tables, their constraints and their grants (spec-availability.md section 2, V19)."""

import uuid
from datetime import date, time

import psycopg
import pytest

from conftest import USER_A, USER_B, connect
from seed import AT, row_id

TABLES = ("week_block", "day_change", "trip", "item_availability")
DAY, NEXT_DAY = date(2026, 3, 10), date(2026, 3, 11)
OTHER = row_id(USER_A, "other item")  # no availability record
TRIP = row_id(USER_A, "trip")

GOOD = {
    "week_block": {"kind": "sleep", "weekdays": [1, 7], "starts": time(22), "ends": time(9)},
    "day_change": {"first_day": DAY, "last_day": DAY, "kind": "off", "created_at": AT},
    "trip": {"first_day": DAY, "last_day": DAY},
    "item_availability": {"item_id": OTHER},
}


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        yield conn


def act_as(conn, user_id):
    conn.execute("SELECT set_config('app.user_id', %s, false)", [str(user_id)])


@pytest.fixture
def app(seeded_database):
    with connect(seeded_database, "app") as conn:
        act_as(conn, USER_A)
        yield conn


def add(conn, table, **override):
    values = {"id": uuid.uuid4(), "user_id": USER_A, **GOOD[table], **override}
    columns, marks = ", ".join(values), ", ".join(["%s"] * len(values))
    conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", list(values.values()))


@pytest.mark.parametrize("table", TABLES)
def test_a_good_row_is_accepted(app, table):
    add(app, table)


@pytest.mark.parametrize(
    "table, fields",
    [
        ("week_block", {"kind": "gym"}),
        ("week_block", {"kind": None}),
        ("week_block", {"weekdays": None}),
        ("week_block", {"weekdays": []}),
        ("week_block", {"weekdays": [0]}),
        ("week_block", {"weekdays": [8]}),
        ("week_block", {"weekdays": [1, 1]}),
        ("week_block", {"weekdays": [1, None]}),
        ("week_block", {"weekdays": [[1], [2]]}),
        ("week_block", {"starts": None}),
        ("week_block", {"ends": None}),
        ("week_block", {"ends": time(22)}),
        ("week_block", {"starts": time(22, 0, 30)}),
        ("week_block", {"ends": time(9, 0, 0, 1)}),
        ("week_block", {"ends": "24:00"}),
        ("day_change", {"first_day": NEXT_DAY}),
        ("day_change", {"first_day": None}),
        ("day_change", {"last_day": None}),
        ("day_change", {"kind": "leave"}),
        ("day_change", {"kind": None}),
        ("day_change", {"created_at": None}),
        ("trip", {"first_day": NEXT_DAY}),
        ("trip", {"first_day": None}),
        ("trip", {"last_day": None}),
        ("item_availability", {"item_id": row_id(USER_A, "item")}),  # a second record
        ("item_availability", {"item_id": None}),
        ("item_availability", {"item_id": row_id(USER_B, "other item")}),
        ("item_availability", {"moment": "night"}),
        ("item_availability", {"needs_home": True, "confirmed_trip_id": row_id(USER_B, "trip")}),
        ("item_availability", {"confirmed_trip_id": TRIP}),
        ("item_availability", {"needs_home": False, "confirmed_due": DAY}),
    ],
)
def test_a_bad_row_is_refused(admin, table, fields):
    with pytest.raises(psycopg.IntegrityError):
        add(admin, table, **fields)


def test_deleting_a_trip_clears_only_its_confirmation(app):
    add(app, "item_availability", needs_home=True, confirmed_trip_id=TRIP, confirmed_due=DAY)

    app.execute("DELETE FROM trip WHERE id = %s", [TRIP])

    query = "SELECT user_id, needs_home, confirmed_trip_id, confirmed_due FROM item_availability WHERE item_id = %s"
    assert app.execute(query, [OTHER]).fetchone() == (USER_A, True, None, DAY)


@pytest.mark.parametrize(
    "query",
    [
        "UPDATE week_block SET kind = kind",
        "UPDATE day_change SET kind = kind",
        "UPDATE trip SET id = id",
        "UPDATE item_availability SET item_id = item_id",
        "DELETE FROM item_availability",
    ],
)
def test_app_may_not(app, query):
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"):
        app.execute(query)


@pytest.mark.parametrize(
    "query",
    [
        "UPDATE trip SET first_day = first_day, last_day = last_day, name = name",
        "UPDATE item_availability SET moment = 'any', needs_home = true, confirmed_trip_id = NULL,"
        " confirmed_due = NULL",
    ],
)
def test_app_may_change(app, query):
    assert app.execute(query).rowcount == 1


@pytest.mark.parametrize("table", TABLES)
def test_ticker_reads_every_users_rows(seeded_database, table):
    with connect(seeded_database, "ticker") as ticker:
        users = ticker.execute(f"SELECT DISTINCT user_id FROM {table} ORDER BY user_id").fetchall()

    assert users == [(USER_A,), (USER_B,)]


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize("query", ["INSERT INTO {} DEFAULT VALUES", "UPDATE {} SET id = id", "DELETE FROM {}"])
def test_ticker_writes_nothing(seeded_database, table, query):
    with (
        connect(seeded_database, "ticker") as ticker,
        pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"),
    ):
        ticker.execute(query.format(table))


@pytest.mark.parametrize("column", ["title", "note", "created_at", "*"])
def test_ticker_reads_no_item_text(seeded_database, column):
    with (
        connect(seeded_database, "ticker") as ticker,
        pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"),
    ):
        ticker.execute(f"SELECT {column} FROM item")
