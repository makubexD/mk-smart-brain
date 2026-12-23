from datetime import UTC, datetime

import psycopg
import pytest

from brain.db.migrate import MigrationError, migrate
from conftest import connect

AT = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def conn(empty_database):
    with connect(empty_database, "owner") as conn:
        yield conn


def write(directory, name, sql):
    (directory / name).write_text(sql, encoding="utf-8")


def tables(conn):
    return {row[0] for row in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}


def recorded(conn):
    return conn.execute("SELECT version, name, applied_at FROM schema_migration ORDER BY version").fetchall()


def test_files_apply_in_number_order(conn, tmp_path):
    write(tmp_path, "0002_second.sql", "ALTER TABLE a ADD COLUMN n int;")
    write(tmp_path, "0001_first.sql", "CREATE TABLE a ();")

    assert migrate(conn, tmp_path, AT) == [1, 2]
    assert recorded(conn) == [(1, "first", AT), (2, "second", AT)]


def test_a_second_run_applies_nothing(conn, tmp_path):
    write(tmp_path, "0001_first.sql", "CREATE TABLE a ();")
    migrate(conn, tmp_path, AT)

    assert migrate(conn, tmp_path, AT) == []
    assert len(recorded(conn)) == 1


def test_a_failing_file_leaves_no_trace(conn, tmp_path):
    write(tmp_path, "0001_first.sql", "CREATE TABLE a ();")
    write(tmp_path, "0002_bad.sql", "CREATE TABLE b (); SELECT 1 / 0;")

    with pytest.raises(psycopg.errors.DivisionByZero):
        migrate(conn, tmp_path, AT)

    assert tables(conn) == {"a", "schema_migration"}
    assert [row[0] for row in recorded(conn)] == [1]


@pytest.mark.parametrize(
    "names",
    [["0001_a.sql", "0003_c.sql"], ["0001_a.sql", "0001_b.sql"], ["0002_b.sql"], ["1_a.sql"]],
    ids=["gap", "duplicate", "first missing", "bad name"],
)
def test_bad_numbering_is_refused_before_anything_runs(conn, tmp_path, names):
    for name in names:
        write(tmp_path, name, "CREATE TABLE IF NOT EXISTS a ();")

    with pytest.raises(MigrationError):
        migrate(conn, tmp_path, AT)

    assert "a" not in tables(conn)


@pytest.mark.parametrize("change", ["edited", "removed"])
def test_a_changed_applied_file_is_refused(conn, tmp_path, change):
    write(tmp_path, "0001_first.sql", "CREATE TABLE a ();")
    migrate(conn, tmp_path, AT)
    if change == "edited":
        write(tmp_path, "0001_first.sql", "CREATE TABLE a (n int);")
    else:
        (tmp_path / "0001_first.sql").unlink()
    write(tmp_path, "0002_second.sql", "CREATE TABLE b ();")
    if change == "removed":
        write(tmp_path, "0001_other.sql", "CREATE TABLE c ();")

    with pytest.raises(MigrationError):
        migrate(conn, tmp_path, AT)

    assert tables(conn) == {"a", "schema_migration"}


def test_a_connection_without_autocommit_is_refused(empty_database, tmp_path):
    with psycopg.connect(empty_database) as conn, pytest.raises(MigrationError):
        migrate(conn, tmp_path, AT)


def test_the_default_directory_applies(fresh_database):
    with connect(fresh_database, "owner") as conn:
        assert "schema_migration" in tables(conn)
