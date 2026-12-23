"""Row-level isolation of every table and view. The catalog is read, so new ones are checked too."""

import psycopg
import pytest
from psycopg import sql

from conftest import USER_A, USER_B, connect
from seed import SEEDS

EXEMPT = "schema_migration"  # no user data
ROW_SECURITY = "row-level security"


def relations(conn, kinds="rpvmf"):
    """(name, kind) of everything in `public` that holds or shows rows."""
    return conn.execute(
        "SELECT relname, relkind::text FROM pg_class"
        " WHERE relnamespace = 'public'::regnamespace AND relkind::text = ANY(%s) AND relname <> %s"
        " ORDER BY relname",
        [list(kinds), EXEMPT],
    ).fetchall()


def columns(conn, table):
    query = (
        "SELECT attname FROM pg_attribute WHERE attrelid = %s::regclass AND attnum > 0"
        " AND NOT attisdropped AND attgenerated = '' ORDER BY attnum"
    )
    return [row[0] for row in conn.execute(query, [f"public.{table}"])]


def user_column(table):
    return "id" if table == "app_user" else "user_id"


def statement(template, table, column=None):
    names = {"table": sql.Identifier(table), "user": sql.Identifier(user_column(table))}
    if column:
        names["column"] = sql.Identifier(column)
    return sql.SQL(template).format(**names)


def act_as(conn, user_id):
    conn.execute("SELECT set_config('app.user_id', %s, false)", [str(user_id)])


def may(conn, table, column, privilege):
    return conn.execute("SELECT has_column_privilege(%s, %s, %s)", [table, column, privilege]).fetchone()[0]


def denied(conn, query, params, reason):
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match=reason):
        conn.execute(query, params)


def check_row_security(conn):
    problems = []
    for name, kind in relations(conn):
        if kind in "rp":
            enabled, forced = conn.execute(
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = %s::regclass",
                [f"public.{name}"],
            ).fetchone()
            if user_column(name) not in columns(conn, name):
                problems.append(f"{name}: no {user_column(name)} column")
            if not (enabled and forced):
                problems.append(f"{name}: row security is not forced")
        elif kind == "v":
            options = conn.execute(
                "SELECT reloptions FROM pg_class WHERE oid = %s::regclass", [f"public.{name}"]
            ).fetchone()[0]
            if not {"security_invoker=true", "security_invoker=on"} & set(options or []):
                problems.append(f"{name}: view without security_invoker")
        else:
            problems.append(f"{name}: cannot have row security")
    return problems


def check_composite_keys(conn):
    """Foreign key checks bypass row security, so a key must not be able to reach another user's row."""
    keys = conn.execute(
        "SELECT t.relname, r.relname, c.confrelid = 'public.app_user'::regclass,"
        " array_agg(a.attname::text ORDER BY k.i), array_agg(b.attname::text ORDER BY k.i),"
        " bool_or(a.attname = 'user_id' AND a.attnotnull)"
        " FROM pg_constraint c"
        " JOIN pg_class t ON t.oid = c.conrelid"
        " JOIN pg_class r ON r.oid = c.confrelid"
        " CROSS JOIN LATERAL unnest(c.conkey, c.confkey) WITH ORDINALITY AS k (source, target, i)"
        " JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.source"
        " JOIN pg_attribute b ON b.attrelid = c.confrelid AND b.attnum = k.target"
        " WHERE c.contype = 'f' AND c.connamespace = 'public'::regnamespace"
        " GROUP BY c.oid, t.relname, r.relname ORDER BY t.relname, c.conname"
    ).fetchall()
    problems = []
    for table, target, to_app_user, sources, targets, user_is_not_null in keys:
        key = f"{table}: key ({', '.join(sources)}) to {target}"
        if to_app_user:
            if (sources, targets) != (["user_id"], ["id"]):
                problems.append(f"{key} is not user_id to id")
        elif not (user_is_not_null and ("user_id", "user_id") in zip(sources, targets)):
            problems.append(f"{key} does not pair a NOT NULL user_id with user_id")
    return problems


def check_backup_grants(conn):
    """Operations B4: `backup` reads everything and writes nothing."""
    tables = conn.execute(
        "SELECT relname,"
        " has_table_privilege('backup', oid, 'SELECT'),"
        " has_table_privilege('backup', oid, 'INSERT, UPDATE, DELETE, TRUNCATE')"
        " OR has_any_column_privilege('backup', oid, 'INSERT, UPDATE')"
        " FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'p', 'v', 'm', 'f')"
    ).fetchall()
    sequences = conn.execute(
        "SELECT relname,"
        " has_sequence_privilege('backup', oid, 'SELECT'),"
        " has_sequence_privilege('backup', oid, 'USAGE, UPDATE')"
        " FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'S'"
    ).fetchall()
    problems = []
    for name, reads, writes in tables + sequences:
        if not reads:
            problems.append(f"{name}: backup cannot read it")
        if writes:
            problems.append(f"{name}: backup can write it")
    return problems


def check_definer_functions(conn):
    rows = conn.execute(
        "SELECT p.proname,"
        " EXISTS (SELECT FROM unnest(p.proconfig) AS c WHERE c LIKE 'search_path=%'),"
        " EXISTS (SELECT FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) AS a"
        "         WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')"
        " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
        " WHERE p.prosecdef AND n.nspname NOT IN ('pg_catalog', 'information_schema')"
    ).fetchall()
    problems = []
    for name, has_search_path, public in rows:
        if not has_search_path:
            problems.append(f"{name}: no fixed search_path")
        if public:
            problems.append(f"{name}: PUBLIC can execute it")
    return problems


def test_each_user_sees_only_their_own_rows(seeded_database):
    with connect(seeded_database, "app") as conn:
        unseeded = {name for name, kind in relations(conn, "rpf")} - set(SEEDS)
        assert not unseeded, "add a function to tests/seed.py"
        act_as(conn, USER_A)
        for name, _ in relations(conn):
            count = "SELECT count(*) FROM {table} WHERE {user} "
            assert conn.execute(statement(count + "= %s", name), [USER_A]).fetchone()[0] > 0, name
            others = statement(count + "IS DISTINCT FROM %s", name)
            assert conn.execute(others, [USER_A]).fetchone()[0] == 0, name


@pytest.mark.parametrize("role", ["app", "owner"])
def test_without_a_user_there_are_no_rows(seeded_database, role):
    with connect(seeded_database, role) as conn:
        for name, _ in relations(conn):
            assert conn.execute(statement("SELECT count(*) FROM {table}", name)).fetchone()[0] == 0, name


def test_a_user_cannot_touch_another_users_rows(seeded_database):
    with connect(seeded_database, "app") as conn:
        act_as(conn, USER_B)

        for name, _ in relations(conn, "rpf"):
            table = f"public.{name}"
            for column in columns(conn, name):
                update = statement("UPDATE {table} SET {column} = {column} WHERE {user} = %s", name, column)
                if may(conn, table, column, "UPDATE"):
                    assert conn.execute(update, [USER_A]).rowcount == 0, f"{name}.{column}"
                    assert conn.execute(update, [USER_B]).rowcount >= 1, f"{name}.{column}"  # control
                else:
                    denied(conn, update, [USER_A], "permission denied")

            delete = statement("DELETE FROM {table} WHERE {user} = %s", name)
            if conn.execute("SELECT has_table_privilege(%s, 'DELETE')", [table]).fetchone()[0]:
                assert conn.execute(delete, [USER_A]).rowcount == 0, name
            else:
                denied(conn, delete, [USER_A], "permission denied")

            insert = statement("INSERT INTO {table} ({user}) VALUES (%s)", name)
            may_insert = may(conn, table, user_column(name), "INSERT")
            denied(conn, insert, [USER_A], ROW_SECURITY if may_insert else "permission denied")

            move = statement("UPDATE {table} SET {user} = %s WHERE {user} = %s", name)
            may_move = may(conn, table, user_column(name), "UPDATE")
            denied(conn, move, [USER_A, USER_B], ROW_SECURITY if may_move else "permission denied")


@pytest.mark.parametrize(
    "check", [check_row_security, check_composite_keys, check_backup_grants, check_definer_functions]
)
def test_the_schema_passes(database, check):
    with psycopg.connect(database) as conn:
        assert check(conn) == []


TABLE = "CREATE TABLE loose (user_id uuid)"
SECURE = "; ALTER TABLE loose ENABLE ROW LEVEL SECURITY; ALTER TABLE loose FORCE ROW LEVEL SECURITY"
FUNCTION = "CREATE FUNCTION loose() RETURNS int LANGUAGE sql SECURITY DEFINER AS 'SELECT 1'"
PARENT = (
    "CREATE TABLE parent (id uuid PRIMARY KEY, user_id uuid NOT NULL, UNIQUE (id, user_id), UNIQUE (user_id, id)); "
)
CHILD = "CREATE TABLE loose (user_id uuid NOT NULL, parent_id uuid, FOREIGN KEY "
UNPAIRED = " does not pair a NOT NULL user_id with user_id"


@pytest.mark.parametrize(
    "check, setup, problem",
    [
        (check_row_security, "CREATE TABLE loose ()" + SECURE, "no user_id column"),
        (check_row_security, TABLE, "row security is not forced"),
        (check_row_security, TABLE + "; ALTER TABLE loose ENABLE ROW LEVEL SECURITY", "row security is not forced"),
        (check_row_security, "CREATE VIEW loose AS SELECT 1", "view without security_invoker"),
        (
            check_composite_keys,
            PARENT + CHILD + "(parent_id) REFERENCES parent (id))",
            "key (parent_id) to parent" + UNPAIRED,
        ),
        (
            check_composite_keys,
            PARENT + CHILD + "(user_id, parent_id) REFERENCES parent (id, user_id))",
            "key (user_id, parent_id) to parent" + UNPAIRED,
        ),
        (
            check_composite_keys,
            PARENT + "CREATE TABLE loose (user_id uuid, parent_id uuid,"
            " FOREIGN KEY (parent_id, user_id) REFERENCES parent (id, user_id))",
            "key (parent_id, user_id) to parent" + UNPAIRED,
        ),
        (
            check_composite_keys,
            "CREATE TABLE loose (user_id uuid NOT NULL REFERENCES app_user (id), other uuid REFERENCES app_user (id))",
            "key (other) to app_user is not user_id to id",
        ),
        (check_backup_grants, TABLE, "backup cannot read it"),
        (check_backup_grants, TABLE + "; GRANT SELECT, INSERT ON loose TO backup", "backup can write it"),
        (check_definer_functions, FUNCTION + "; REVOKE EXECUTE ON FUNCTION loose() FROM PUBLIC", "no fixed search_path"),
        (check_definer_functions, FUNCTION + " SET search_path = pg_catalog", "PUBLIC can execute it"),
    ],
)
def test_the_check_reports_each_fault(database, check, setup, problem):
    with psycopg.connect(database) as conn:
        conn.execute(setup)
        problems = check(conn)
        conn.rollback()

    assert problems == [f"loose: {problem}"]


def test_a_key_that_starts_with_the_user_is_not_reported(database):
    with psycopg.connect(database) as conn:
        conn.execute(PARENT + CHILD + "(user_id, parent_id) REFERENCES parent (user_id, id))")
        problems = check_composite_keys(conn)
        conn.rollback()

    assert problems == []
