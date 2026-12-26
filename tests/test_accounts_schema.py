import uuid
from datetime import UTC, datetime

import psycopg
import pytest

from conftest import connect

AT = datetime(2026, 1, 1, tzinfo=UTC)
A, B = uuid.UUID(int=1), uuid.UUID(int=2)


def add_user(conn, user_id, is_owner=False):
    conn.execute(
        "INSERT INTO app_user (id, display_name, is_owner, created_at) VALUES (%s, 'Test', %s, %s)",
        [user_id, is_owner, AT],
    )


def add_identity(conn, user_id, external_id, channel="telegram"):
    conn.execute(
        "INSERT INTO user_identity (user_id, channel, external_id, linked_at) VALUES (%s, %s, %s, %s)",
        [user_id, channel, external_id, AT],
    )


@pytest.fixture
def seeded(fresh_database):
    """Users A (the owner) and B, each with an identity and a setting."""
    with psycopg.connect(fresh_database) as conn:
        for user_id, external_id, is_owner in ((A, "1001", True), (B, "1002", False)):
            add_user(conn, user_id, is_owner)
            add_identity(conn, user_id, external_id)
            conn.execute("INSERT INTO user_setting (user_id, key, value) VALUES (%s, 'k', '1')", [user_id])
    return fresh_database


def as_app(database, user_id):
    conn = connect(database, "app")
    conn.execute("SELECT set_config('app.user_id', %s, false)", [str(user_id)])
    return conn


def test_a_new_user_gets_the_default_time_zone(seeded):
    with as_app(seeded, A) as conn:
        assert conn.execute("SELECT timezone, status FROM app_user").fetchall() == [("America/Lima", "active")]


def test_a_chat_account_never_belongs_to_two_users(seeded):
    with psycopg.connect(seeded) as conn:
        add_user(conn, uuid.UUID(int=3))
        with pytest.raises(psycopg.errors.UniqueViolation):
            add_identity(conn, uuid.UUID(int=3), "1001")


def test_one_identity_per_channel_per_user(seeded):
    with psycopg.connect(seeded) as conn, pytest.raises(psycopg.errors.UniqueViolation):
        add_identity(conn, A, "9999")


def test_there_is_at_most_one_owner(seeded):
    with psycopg.connect(seeded) as conn, pytest.raises(psycopg.errors.UniqueViolation):
        add_user(conn, uuid.UUID(int=3), is_owner=True)


def test_ticker_reads_identities_time_zones_and_settings_of_everyone(seeded):
    with connect(seeded, "ticker") as conn:
        for query in (
            "SELECT id, timezone, status FROM app_user",
            "SELECT user_id, channel, linked_at, blocked_at FROM user_identity",
            "SELECT * FROM user_setting",
        ):
            assert len(conn.execute(query).fetchall()) == 2


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT display_name FROM app_user",
        "UPDATE app_user SET timezone = 'UTC'",
        "DELETE FROM app_user",
        "INSERT INTO app_user (id) VALUES (gen_random_uuid())",
        "INSERT INTO user_identity (user_id) VALUES (gen_random_uuid())",
        "UPDATE user_identity SET blocked_at = NULL",
        "DELETE FROM user_identity",
        "INSERT INTO user_setting VALUES (gen_random_uuid(), 'x', '1')",
        "UPDATE user_setting SET value = '2'",
        "DELETE FROM user_setting",
    ],
)
def test_ticker_cannot_write_them_or_read_names(seeded, statement):
    with connect(seeded, "ticker") as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app_user SET status = 'disabled'",
        "UPDATE app_user SET is_owner = true",
        "INSERT INTO user_identity VALUES (current_setting('app.user_id')::uuid, 'whatsapp', '1', '2026-01-01Z')",
        "DELETE FROM user_identity",
    ],
)
def test_app_cannot_change_status_ownership_or_identities(seeded, statement):
    with as_app(seeded, B) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(statement)


def test_app_can_change_what_it_is_granted(seeded):
    with as_app(seeded, B) as conn:
        for statement in (
            "UPDATE app_user SET display_name = 'Other', timezone = 'UTC'",
            "UPDATE user_identity SET blocked_at = '2026-01-02Z'",
            "UPDATE user_setting SET value = '2'",
            "DELETE FROM user_setting",
            "INSERT INTO user_setting VALUES (current_setting('app.user_id')::uuid, 'x', '1')",
        ):
            assert conn.execute(statement).rowcount == 1
