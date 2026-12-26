"""The rules the roles and tables must keep (spec-accounts.md sections 3 and 7). The catalog is read.

`restore` runs them on what it rebuilt, and the tests on the schema.
"""

import psycopg

from brain.db.roles import ROLES

EXEMPT = "schema_migration"  # no user data
_BYPASS_ROW_SECURITY = ("ticker", "resolver", "backup")
_NO_LOGIN = "resolver"


def relations(conn: psycopg.Connection, kinds: str = "rpvmf") -> list[tuple[str, str]]:
    """(name, kind) of everything in `public` that holds or shows rows."""
    return conn.execute(
        "SELECT relname, relkind::text FROM pg_class"
        " WHERE relnamespace = 'public'::regnamespace AND relkind::text = ANY(%s) AND relname <> %s"
        " ORDER BY relname",
        [list(kinds), EXEMPT],
    ).fetchall()


def columns(conn: psycopg.Connection, table: str) -> list[str]:
    query = (
        "SELECT attname FROM pg_attribute WHERE attrelid = %s::regclass AND attnum > 0"
        " AND NOT attisdropped AND attgenerated = '' ORDER BY attnum"
    )
    return [row[0] for row in conn.execute(query, [f"public.{table}"])]


def user_column(table: str) -> str:
    return "id" if table == "app_user" else "user_id"


def check_row_security(conn: psycopg.Connection) -> list[str]:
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


def check_other_roles(conn: psycopg.Connection) -> list[str]:
    """Roles besides the app's and the caller's that could read everything or log in.

    `restore` asks before and after loading: a forged backup runs its own code on the server.
    """
    query = (
        "SELECT rolname FROM pg_roles WHERE (rolsuper OR rolcanlogin)"
        " AND rolname <> current_user AND (rolsuper OR NOT rolname = ANY(%s)) ORDER BY rolname"
    )
    return [f"{name}: a role the app does not make" for (name,) in conn.execute(query, [list(ROLES)])]


def check_roles(conn: psycopg.Connection) -> list[str]:
    """Accounts A5."""
    rows = conn.execute(
        "SELECT rolname, rolsuper, rolbypassrls, rolcanlogin FROM pg_roles WHERE rolname = ANY(%s) ORDER BY rolname",
        [list(ROLES)],
    ).fetchall()
    problems = [f"{name}: the role is missing" for name in sorted(set(ROLES) - {row[0] for row in rows})]
    for name, is_superuser, bypasses, can_log_in in rows:
        if is_superuser:
            problems.append(f"{name}: is a superuser")
        if bypasses != (name in _BYPASS_ROW_SECURITY):
            problems.append(f"{name}: wrong on bypassing row security")
        if name == _NO_LOGIN and can_log_in:
            problems.append(f"{name}: can log in")
    return problems
