"""Creating an item (spec-items.md sections 3 and 5)."""

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from brain import items
from brain.db.session import as_user, connect
from brain.errors import NotFound
from conftest import PASSWORDS, USER_A, USER_B
from seed import AT, row_id

CATEGORY, PROJECT, PERSON = (row_id(USER_A, name) for name in ("category", "project", "person"))
DAY = date(2026, 2, 1)
INSTANT = datetime(2026, 2, 3, 15, 30, tzinfo=UTC)


def app_connection(database):
    return connect(make_conninfo(database, user="app", password=PASSWORDS["app"]))


@pytest.fixture
def conn(seeded_database):
    with app_connection(seeded_database) as conn:
        yield conn


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        yield conn


def counts(admin):
    return [admin.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("item", "item_date", "item_person")]


def dates(admin, item_id):
    query = "SELECT role, first_day, last_day, at FROM item_date WHERE item_id = %s ORDER BY role"
    return admin.execute(query, [item_id]).fetchall()


def people(admin, item_id):
    query = "SELECT person_id, role FROM item_person WHERE item_id = %s ORDER BY role"
    return admin.execute(query, [item_id]).fetchall()


def title(admin, item_id):
    return admin.execute("SELECT title FROM item WHERE id = %s", [item_id]).fetchone()[0]


def test_every_field_is_stored(conn, admin):
    created = items.create(
        conn,
        USER_A,
        AT,
        "  Pagar la luz ",
        note=" en el banco ",
        category_id=CATEGORY,
        project_id=PROJECT,
        is_private=True,
        urgent=True,
        proof="ask",
        also_called=["luz", " recibo "],
        source_text="  pagar la luz!  ",
        source_key="telegram:1:0",
        dates={"due": items.Day(DAY, DAY + timedelta(days=2)), "on": items.At(INSTANT)},
        people=[(PERSON, "for"), (PERSON, "counterparty"), (PERSON, "for")],
    )

    assert created.new is True
    row = admin.execute(
        "SELECT user_id, title, note, state, closed_at, category_id, project_id, is_private, urgent, proof,"
        " also_called, source_text, source_key, created_at, updated_at FROM item WHERE id = %s",
        [created.item_id],
    ).fetchone()
    assert row == (
        USER_A, "Pagar la luz", "en el banco", "open", None, CATEGORY, PROJECT, True, True, "ask",
        ["luz", "recibo"], "  pagar la luz!  ", "telegram:1:0", AT, AT,
    )  # fmt: skip
    assert dates(admin, created.item_id) == [
        ("due", DAY, DAY + timedelta(days=2), None),
        ("on", None, None, INSTANT),
    ]
    assert people(admin, created.item_id) == [(PERSON, "counterparty"), (PERSON, "for")]


def test_the_same_source_message_is_one_item(conn, admin):
    key = items.source_key("telegram", 7, 0)
    fields = {"source_key": key, "dates": {"due": items.Day(DAY, DAY)}, "people": [(PERSON, "for")]}
    first = items.create(conn, USER_A, AT, "Pagar", **fields)
    before = counts(admin)

    second = items.create(conn, USER_A, AT, "Pagar", **fields)

    assert (first.new, second) == (True, items.Created(first.item_id, False))
    assert counts(admin) == before


def test_the_same_source_message_at_once_is_one_item(seeded_database, conn, admin):
    fields = {"source_key": "telegram:7:0", "dates": {"due": items.Day(DAY, DAY)}, "people": [(PERSON, "for")]}
    before = counts(admin)
    with app_connection(seeded_database) as second:
        with ThreadPoolExecutor() as pool:
            with as_user(conn, USER_A):
                first = items.create_in(conn, USER_A, AT, "Pagar", **fields)
                other = pool.submit(items.create, second, USER_A, AT, "Pagar", **fields)
                deadline = time.monotonic() + 10
                while not admin.execute("SELECT count(*) FROM pg_locks WHERE NOT granted").fetchone()[0]:
                    assert time.monotonic() < deadline and not other.done(), "the second did not wait"
                    time.sleep(0.01)
            assert other.result(timeout=10) == items.Created(first.item_id, False)

    assert first.new is True
    assert counts(admin) == [count + 1 for count in before]


def test_the_source_key_names_channel_message_and_position():
    keys = [items.source_key(*parts) for parts in (("telegram", 7, 0), ("telegram", 7, 1), ("whatsapp", 7, 0))]

    assert len(set(keys)) == 3


def test_the_same_text_in_two_messages_is_two_items(conn):
    first = items.create(conn, USER_A, AT, "Pagar", source_key="telegram:1:0")
    second = items.create(conn, USER_A, AT, "Pagar", source_key="telegram:2:0")

    assert first.new and second.new and first.item_id != second.item_id


def test_an_item_needs_no_date(conn, admin):
    created = items.create(conn, USER_A, AT, "Algún día")

    assert dates(admin, created.item_id) == []


def test_a_blank_title_takes_the_source_text(conn, admin):
    created = items.create(conn, USER_A, AT, "  ", source_text=" pagar luz ")

    assert title(admin, created.item_id) == "pagar luz"


def test_a_naive_instant_is_refused():
    with pytest.raises(ValueError):
        items.At(datetime(2026, 1, 1))


REFUSED = {
    "another user's category": (NotFound, {"category_id": row_id(USER_B, "category")}),
    "another user's project": (NotFound, {"project_id": row_id(USER_B, "project")}),
    "another user's person": (NotFound, {"people": [(row_id(USER_B, "person"), "for")]}),
    "an unknown person": (NotFound, {"people": [(uuid.UUID(int=9), "for")]}),
    "a bad person role": (ValueError, {"people": [(PERSON, "boss")]}),
    "a bad date role": (ValueError, {"dates": {"end": items.Day(DAY, DAY)}}),
    "a backwards range": (ValueError, {"dates": {"due": items.Day(DAY, DAY - timedelta(days=1))}}),
    "an instant as a day": (ValueError, {"dates": {"due": items.Day(INSTANT, INSTANT)}}),
    "not a date": (ValueError, {"dates": {"due": DAY}}),
    "a bad proof": (ValueError, {"proof": "maybe"}),
    "a blank word": (ValueError, {"also_called": [" "]}),
    "a blank title and text": (ValueError, {"title": " ", "source_text": "\n"}),
}


@pytest.mark.parametrize("error, fields", REFUSED.values(), ids=REFUSED)
def test_a_refused_item_leaves_nothing(conn, admin, error, fields):
    before = counts(admin)

    with pytest.raises(error):
        items.create(conn, USER_A, AT, **{"title": "Pagar"} | fields)

    assert counts(admin) == before


@pytest.mark.parametrize("error, fields", REFUSED.values(), ids=REFUSED)
def test_a_refusal_caught_inside_a_transaction_leaves_nothing(conn, admin, error, fields):
    before = counts(admin)

    with as_user(conn, USER_A):
        with pytest.raises(error):
            items.create_in(conn, USER_A, AT, **{"title": "Pagar"} | fields)
        items.create_in(conn, USER_A, AT, "Otra")

    assert counts(admin) == [before[0] + 1, *before[1:]]
