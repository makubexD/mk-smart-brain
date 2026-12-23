import psycopg
import pytest

from brain.db.roles import create_roles, prepare_database
from conftest import PASSWORDS, connect

NAMES = ["owner", "app", "ticker", "backup", "resolver"]


def names_where(database, column):
    query = f"SELECT rolname FROM pg_roles WHERE rolname = ANY(%s) AND {column}"
    with psycopg.connect(database) as conn:
        return {row[0] for row in conn.execute(query, [NAMES])}


def test_no_role_is_a_superuser(database):
    assert names_where(database, "rolsuper") == set()


def test_only_three_roles_bypass_row_security(database):
    assert names_where(database, "rolbypassrls") == {"ticker", "resolver", "backup"}


def test_resolver_cannot_log_in(database):
    assert names_where(database, "rolcanlogin") == {"owner", "app", "ticker", "backup"}


def test_running_twice_succeeds(empty_database):
    with psycopg.connect(empty_database) as conn:
        for _ in range(2):
            create_roles(conn, PASSWORDS)
            prepare_database(conn)


def test_without_passwords_they_are_unchanged(database):
    with psycopg.connect(database) as conn:
        create_roles(conn)
    with connect(database, "app") as conn:
        assert conn.execute("SELECT current_user").fetchone()[0] == "app"


@pytest.mark.parametrize("statement", ["CREATE TABLE t ()", "CREATE TEMPORARY TABLE t ()"])
def test_app_cannot_create_tables(empty_database, statement):
    with connect(empty_database, "app") as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(statement)
