"""spec-api.md section 2: making, finding, using and revoking keys."""

import hashlib
import uuid
from datetime import timedelta

import pytest

from brain import api_keys
from brain.db.session import as_user
from brain.errors import NotFound
from conftest import USER_A, USER_B, connect
from seed import AT


@pytest.fixture
def owner(seeded_database):
    with connect(seeded_database, "owner") as conn:
        yield conn


@pytest.fixture
def app(seeded_database):
    with connect(seeded_database, "app") as conn:
        yield conn


def create(conn, name, see_private=False, user_id=USER_A):
    with as_user(conn, user_id):
        return api_keys.create_in(conn, user_id, AT, name, see_private)


def names(conn, user_id=USER_A):
    with as_user(conn, user_id):
        return [key.name for key in api_keys.list_in(conn, user_id)]


def found(conn, name):
    with as_user(conn, USER_A):
        return api_keys.find_in(conn, USER_A, name)


def revoke(conn, key_id):
    with as_user(conn, USER_A):
        api_keys.revoke_in(conn, USER_A, AT, key_id)


def touch(conn, key_id, at):
    with as_user(conn, USER_A):
        api_keys.touch_in(conn, USER_A, at, key_id)
    return found(conn, "visa").last_used_at


def test_a_made_key_resolves_and_only_its_hash_is_stored(owner, app, seeded_database):
    key = create(owner, "  visa  ", see_private=True)

    assert api_keys.well_formed(key)
    assert api_keys.resolve(app, key) == (USER_A, found(app, "visa").id, True)
    with connect(seeded_database, "owner") as conn, as_user(conn, USER_A):
        row = conn.execute("SELECT * FROM api_key WHERE name = 'visa'").fetchone()
    assert hashlib.sha256(key.encode()).digest() in row
    assert key not in str(row)


def test_two_keys_differ():
    assert api_keys.new_key() != api_keys.new_key()


def test_live_keys_are_listed_by_name_for_their_user(owner, app):
    create(owner, "visa")
    create(owner, "auto")
    create(owner, "moto", user_id=USER_B)

    assert names(app) == ["auto", "casa", "visa"]

    revoke(app, found(app, "auto").id)

    assert names(app) == ["casa", "visa"]


def test_a_taken_name_is_refused_and_a_revoked_one_is_free_again(owner, app):
    first = create(owner, "visa")
    with pytest.raises(ValueError, match="taken"):
        create(owner, "visa ")

    revoke(app, found(app, "visa").id)
    second = create(owner, "visa")

    assert api_keys.resolve(app, first) is None
    assert api_keys.resolve(app, second) is not None


@pytest.mark.parametrize("name", ["", "   ", "x" * 41, "a\nb", "a\u2028b", "a\0b"])
def test_a_bad_name_is_refused(owner, name):
    with pytest.raises(ValueError):
        create(owner, name)

    assert names(owner) == ["casa"]


def test_a_name_of_forty_characters_is_accepted(owner):
    create(owner, f"  {'x' * 40}  ")

    assert "x" * 40 in names(owner)


@pytest.mark.parametrize(
    "key",
    [
        "",
        "brain_",
        "brain_" + "a" * 42,
        "brain_" + "a" * 44,
        "Brain_" + "a" * 43,
        "brain_" + "a" * 42 + "+",
        "brain_" + "a" * 42 + "ñ",
        "brain_" + "a" * 43 + "\n",
    ],
)
def test_a_malformed_key_makes_no_query(key):
    assert api_keys.resolve(object(), key) is None  # an object with no `execute`: a query would fail


def test_an_unknown_key_resolves_to_nothing(app):
    assert api_keys.resolve(app, api_keys.new_key()) is None


def test_two_touches_in_a_minute_write_once(owner, app):
    create(owner, "visa")
    key_id = found(app, "visa").id

    assert touch(app, key_id, AT) == AT
    assert touch(app, key_id, AT + timedelta(seconds=60)) == AT
    assert touch(app, key_id, AT + timedelta(seconds=61)) == AT + timedelta(seconds=61)


def test_revoking_twice_or_an_unknown_key_is_not_found(owner, app):
    create(owner, "visa")
    key_id = found(app, "visa").id
    revoke(app, key_id)

    for missing in (key_id, uuid.uuid4()):
        with pytest.raises(NotFound):
            revoke(app, missing)
    with pytest.raises(NotFound):
        found(app, "visa")


def test_another_users_key_is_not_found(owner, app):
    create(owner, "moto", user_id=USER_B)

    with pytest.raises(NotFound):
        found(app, "moto")


@pytest.mark.parametrize(
    "call",
    [
        lambda conn: api_keys.create_in(conn, USER_A, AT, "visa", False),
        lambda conn: api_keys.list_in(conn, USER_A),
        lambda conn: api_keys.find_in(conn, USER_A, "casa"),
        lambda conn: api_keys.revoke_in(conn, USER_A, AT, uuid.uuid4()),
        lambda conn: api_keys.touch_in(conn, USER_A, AT, uuid.uuid4()),
    ],
)
def test_outside_the_users_transaction_it_raises(app, call):
    with pytest.raises(RuntimeError, match="as_user"):
        call(app)
