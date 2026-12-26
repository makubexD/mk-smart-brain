import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from functools import partial

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from brain import accounts
from brain.db.session import as_user, connect
from conftest import PASSWORDS, USER_A, USER_B
from seed import AT

ID_A, ID_B = str(USER_A), str(USER_B)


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


def add_whatsapp(admin, user_id):
    admin.execute(
        "INSERT INTO user_identity (user_id, channel, external_id, linked_at) VALUES (%s, 'whatsapp', %s, %s)",
        [user_id, str(user_id), AT],
    )


def channels(admin, user_id):
    query = "SELECT channel FROM user_identity WHERE user_id = %s ORDER BY channel"
    return [row[0] for row in admin.execute(query, [user_id])]


def test_a_linked_active_user_resolves(conn):
    assert accounts.resolve_identity(conn, "telegram", ID_A) == USER_A


@pytest.mark.parametrize("channel, external_id", [("telegram", "unknown"), ("whatsapp", ID_A)])
def test_an_unknown_identity_resolves_to_nothing(conn, channel, external_id):
    assert accounts.resolve_identity(conn, channel, external_id) is None


def test_a_disabled_user_is_not_resolved(conn, admin):
    admin.execute("UPDATE app_user SET status = 'disabled' WHERE id = %s", [USER_A])

    assert accounts.resolve_identity(conn, "telegram", ID_A) is None


def test_the_only_channel_cannot_be_unlinked(conn, admin):
    assert accounts.unlink_identity(conn, USER_A, "telegram") is False
    assert channels(admin, USER_A) == ["telegram"]


def test_one_of_two_channels_is_removed_for_the_current_user_only(conn, admin):
    add_whatsapp(admin, USER_A)
    add_whatsapp(admin, USER_B)

    assert accounts.unlink_identity(conn, USER_A, "telegram") is True
    assert channels(admin, USER_A) == ["whatsapp"]
    assert channels(admin, USER_B) == ["telegram", "whatsapp"]


def test_two_concurrent_unlinks_leave_one_channel(seeded_database, admin):
    add_whatsapp(admin, USER_A)
    waiting = "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
    with app_connection(seeded_database) as first, app_connection(seeded_database) as second:
        with ThreadPoolExecutor() as pool:
            with as_user(first, USER_A):
                assert first.execute("SELECT unlink_identity('telegram')").fetchone()[0]
                other = pool.submit(accounts.unlink_identity, second, USER_A, "whatsapp")
                deadline = time.monotonic() + 10
                while not admin.execute(waiting).fetchone()[0]:
                    assert time.monotonic() < deadline and not other.done(), "the second did not wait"
                    time.sleep(0.01)
            assert other.result(timeout=10) is False

    assert channels(admin, USER_A) == ["whatsapp"]


def make_owner(admin, user_id):
    admin.execute("UPDATE app_user SET is_owner = true WHERE id = %s", [user_id])


def test_the_owner_is_found_with_no_user_set(conn, admin):
    make_owner(admin, USER_A)
    assert accounts.owner_id(conn) == USER_A


def test_a_disabled_owner_is_not_found(conn, admin):
    make_owner(admin, USER_A)
    admin.execute("UPDATE app_user SET status = 'disabled' WHERE id = %s", [USER_A])
    assert accounts.owner_id(conn) is None


def test_without_an_owner_there_is_none(conn):
    assert accounts.owner_id(conn) is None


@pytest.mark.parametrize("role", ["ticker", "backup"])
@pytest.mark.parametrize("call", ["resolve_identity('telegram', '1')", "unlink_identity('telegram')", "owner_id()"])
def test_other_roles_cannot_execute_the_functions(seeded_database, role, call):
    dsn = make_conninfo(seeded_database, user=role, password=PASSWORDS[role])
    with connect(dsn) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege, match="function"):
        conn.execute(f"SELECT {call}")


def profile(admin, user_id):
    return admin.execute("SELECT timezone, display_name FROM app_user WHERE id = %s", [user_id]).fetchone()


def test_a_valid_zone_and_name_are_stored(conn, admin):
    accounts.set_timezone(conn, USER_A, "Europe/Madrid", AT)
    accounts.set_display_name(conn, USER_A, "Ana")

    assert profile(admin, USER_A) == ("Europe/Madrid", "Ana")
    assert profile(admin, USER_B) == ("America/Lima", "Test")


@pytest.mark.parametrize(
    "setter, value",
    [
        (partial(accounts.set_timezone, at=AT), "Mars/Olympus"),
        (partial(accounts.set_timezone, at=AT), "localtime"),
        (partial(accounts.set_timezone, at=AT), "Factory"),
        (accounts.set_display_name, ""),
        (accounts.set_display_name, "   "),
    ],
)
def test_a_bad_value_is_refused(conn, admin, setter, value):
    with pytest.raises(ValueError):
        setter(conn, USER_A, value)

    assert profile(admin, USER_A) == ("America/Lima", "Test")


def test_zone_and_name_change_in_one_transaction(conn, admin):
    with as_user(conn, USER_A):
        accounts.set_timezone_in(conn, USER_A, "Europe/Madrid", AT)
        accounts.set_display_name_in(conn, USER_A, "Ana")

    assert profile(admin, USER_A) == ("Europe/Madrid", "Ana")


def test_an_exception_after_both_changes_undoes_them(conn, admin):
    with pytest.raises(RuntimeError), as_user(conn, USER_A):
        accounts.set_timezone_in(conn, USER_A, "Europe/Madrid", AT)
        accounts.set_display_name_in(conn, USER_A, "Ana")
        raise RuntimeError

    assert profile(admin, USER_A) == ("America/Lima", "Test")


@pytest.mark.parametrize("current", [None, USER_B], ids=["no transaction", "another user"])
@pytest.mark.parametrize(
    "setter, value",
    [(partial(accounts.set_timezone_in, at=AT), "Europe/Madrid"), (accounts.set_display_name_in, "Ana")],
)
def test_a_profile_change_without_the_users_transaction_raises(conn, admin, current, setter, value):
    with pytest.raises(RuntimeError, match="as_user"):
        with as_user(conn, current) if current else nullcontext():
            setter(conn, USER_A, value)

    assert profile(admin, USER_A) == ("America/Lima", "Test")
    assert profile(admin, USER_B) == ("America/Lima", "Test")
