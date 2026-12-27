"""spec-api.md sections 2 and 4: remembering a write, so that a repeat of it changes nothing."""

import uuid
from datetime import timedelta

import psycopg
import pytest

from brain import api_requests
from brain.db.session import as_user
from brain.lists import MAX_NAME
from conftest import USER_A, connect
from seed import AT, row_id

KEY_ID = row_id(USER_A, "api_key")
KEEP_DAYS = 30


@pytest.fixture
def app(seeded_database):
    with connect(seeded_database, "app") as conn:
        yield conn


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        yield conn


def add(conn, value, at=AT):
    with as_user(conn, USER_A):
        api_requests.add_in(conn, USER_A, KEY_ID, value, b"hash", 200, {"item_id": "x"}, at)


def find(conn, value, key_id=KEY_ID):
    with as_user(conn, USER_A):
        return api_requests.find_in(conn, USER_A, key_id, value)


def used(conn, value, key_id=KEY_ID):
    with as_user(conn, USER_A):
        return api_requests.used_in(conn, USER_A, key_id, value)


def test_a_stored_request_is_found_by_its_key_only(app):
    add(app, "one")

    assert find(app, "one") == api_requests.Stored(b"hash", 200, {"item_id": "x"})
    assert find(app, "two") is None
    assert find(app, "one", uuid.uuid4()) is None


def test_prune_removes_only_what_is_older_than_the_days_kept(app):
    now = AT + timedelta(days=100)
    add(app, "exact", now - timedelta(days=KEEP_DAYS))
    add(app, "older", now - timedelta(days=KEEP_DAYS, seconds=1))

    with as_user(app, USER_A):
        api_requests.prune_in(app, USER_A, now, KEEP_DAYS)

    assert find(app, "exact") is not None
    assert find(app, "older") is None


@pytest.mark.parametrize(
    "table, column, stored_as",
    [
        ("completion", "request_key", "{}"),
        ("completion", "request_key", "ledger:rest:{}"),
        ("ledger_entry", "request_key", "{}"),
        ("ledger_entry", "request_key", "rest:{}"),
        ("ledger_entry", "request_key", "{}:up"),
        ("item", "source_key", "{}:0"),
        ("capture_part", "source_key", "{}:0"),
    ],
)
def test_used_finds_what_was_made_with_a_value(app, admin, table, column, stored_as):
    assert not used(app, "one")

    stored = stored_as.format(api_requests.derived_key(KEY_ID, "one"))
    if table == "ledger_entry":  # append-only, so a copy of the seeded entry
        admin.execute(
            "INSERT INTO ledger_entry (id, user_id, item_id, entry_type, amount, currency, occurred_on, recorded_at,"
            " request_key) SELECT gen_random_uuid(), user_id, item_id, entry_type, amount, currency, occurred_on,"
            " recorded_at, %s FROM ledger_entry WHERE id = %s",
            [stored, row_id(USER_A, table)],
        )
    else:
        admin.execute(f"UPDATE {table} SET {column} = %s WHERE id = %s", [stored, row_id(USER_A, table)])

    assert used(app, "one")
    assert not used(app, "one", uuid.uuid4())


@pytest.mark.parametrize("value", ["x", "x" * 144, "!~"])
def test_a_value_of_visible_ascii_is_well_formed(value):
    assert api_requests.well_formed(value)


@pytest.mark.parametrize("value", ["x" * 145, "", "a b", "año", "a\n"])
def test_another_value_is_not_well_formed(value):
    assert not api_requests.well_formed(value)


def test_every_key_derived_from_the_longest_value_fits():
    key = api_requests.derived_key(uuid.uuid4(), "x" * api_requests.MAX_KEY)

    assert api_requests.MAX_KEY == 144
    for derived in (f"ledger:rest:{key}", f"rest:{key}:up", f"{key}:0"):
        assert len(derived) <= MAX_NAME
