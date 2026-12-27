"""spec-api.md section 2: what `app` may do with a key, and which key `resolve_api_key` finds."""

import hashlib
import uuid

import psycopg
import pytest

from brain.db.checks import check_row_security
from conftest import USER_A, connect
from seed import AT, row_id

HASH = hashlib.sha256(USER_A.bytes).digest()  # the key `seed.py` gives user A
RESOLVE = "SELECT user_id, key_id, can_see_private FROM resolve_api_key(%s)"


@pytest.fixture
def conn(seeded_database):
    with connect(seeded_database, "app") as conn:
        conn.execute("SELECT set_config('app.user_id', %s, false)", [str(USER_A)])
        yield conn


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        yield conn


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO api_key (id, user_id, name, key_hash, can_see_private, created_at)"
        " VALUES (gen_random_uuid(), current_setting('app.user_id')::uuid, 'x', '', true, '2026-01-01Z')",
        "SELECT key_hash FROM api_key",
        "SELECT * FROM api_key",
        "UPDATE api_key SET can_see_private = true",
        "UPDATE api_key SET name = 'x'",
        "DELETE FROM api_key",
    ],
)
def test_app_has_only_its_grants(conn, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(statement)


def test_app_reads_uses_and_revokes(conn):
    query = "SELECT id, user_id, name, can_see_private, created_at, last_used_at, revoked_at FROM api_key"
    assert conn.execute(query).fetchall() == [(row_id(USER_A, "api_key"), USER_A, "casa", False, AT, None, None)]
    assert conn.execute("UPDATE api_key SET last_used_at = %s", [AT]).rowcount == 1
    assert conn.execute("UPDATE api_key SET revoked_at = %s", [AT]).rowcount == 1


@pytest.mark.parametrize("value", ["NULL", "'2026-02-01Z'"])
def test_a_revocation_cannot_be_undone_or_moved(conn, value):
    conn.execute("UPDATE api_key SET revoked_at = %s", [AT])

    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(f"UPDATE api_key SET revoked_at = {value}")


def test_nobody_changes_what_a_key_sees(admin):
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute("UPDATE api_key SET can_see_private = NOT can_see_private")


def test_a_name_is_free_again_after_a_revocation(admin):
    insert = (
        "INSERT INTO api_key (id, user_id, name, key_hash, can_see_private, created_at)"
        " VALUES (%s, %s, 'casa', %s, false, %s)"
    )
    again = [uuid.uuid4(), USER_A, hashlib.sha256(b"other").digest(), AT]
    with pytest.raises(psycopg.errors.UniqueViolation):
        admin.execute(insert, again)

    admin.execute("UPDATE api_key SET revoked_at = %s WHERE user_id = %s", [AT, USER_A])
    admin.execute(insert, again)


def test_two_keys_never_share_a_hash(admin):
    with pytest.raises(psycopg.errors.UniqueViolation):
        admin.execute(
            "INSERT INTO api_key (id, user_id, name, key_hash, can_see_private, created_at)"
            " VALUES (gen_random_uuid(), %s, 'visa', %s, false, %s)",
            [USER_A, HASH, AT],
        )


def test_a_live_key_is_found_with_no_user_set(seeded_database):
    with connect(seeded_database, "app") as conn:
        assert conn.execute(RESOLVE, [HASH]).fetchall() == [(USER_A, row_id(USER_A, "api_key"), False)]
        assert conn.execute(RESOLVE, [bytes(32)]).fetchall() == []


@pytest.mark.parametrize(
    "change",
    ["UPDATE api_key SET revoked_at = '2026-01-02Z'", "UPDATE app_user SET status = 'disabled'"],
)
def test_a_revoked_key_or_a_disabled_user_is_not_found(conn, admin, change):
    admin.execute(change)

    assert conn.execute(RESOLVE, [HASH]).fetchall() == []


@pytest.mark.parametrize("role", ["ticker", "backup", "owner"])
def test_other_roles_cannot_call_the_function(seeded_database, role):
    with connect(seeded_database, role) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege, match="function"):
        conn.execute(RESOLVE, [HASH])


def test_row_security_is_complete(database):
    with psycopg.connect(database) as conn:
        assert check_row_security(conn) == []
