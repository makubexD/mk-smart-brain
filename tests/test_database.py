import psycopg
import pytest
from conftest import connect


def one(dsn, query):
    with psycopg.connect(dsn) as conn:
        return conn.execute(query).fetchone()[0]


def test_shared_database_is_brain_test(database):
    assert one(database, "SELECT current_database()") == "brain_test"


def test_server_is_postgresql_17(database):
    assert one(database, "SHOW server_version_num").startswith("17")


@pytest.fixture(scope="module")
def seen():
    return []


@pytest.mark.parametrize("use", [1, 2])
def test_each_empty_database_is_new_and_empty(use, empty_database, seen):
    with psycopg.connect(empty_database) as conn:
        tables = conn.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'").fetchone()[0]
        conn.execute("CREATE TABLE left_behind ()")
    name = one(empty_database, "SELECT current_database()")

    assert tables == 0
    assert name not in seen
    seen.append(name)


def test_app_cannot_create_a_temporary_table_in_a_cloned_database(fresh_database):
    with connect(fresh_database, "app") as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("CREATE TEMPORARY TABLE t ()")
