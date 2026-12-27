"""The database roles of spec-accounts.md section 3. Both functions need a superuser connection."""

import psycopg
from psycopg import sql

_ATTRIBUTES = {
    "owner": "LOGIN NOBYPASSRLS",
    "app": "LOGIN NOBYPASSRLS",
    "ticker": "LOGIN BYPASSRLS",
    "backup": "LOGIN BYPASSRLS",
    "resolver": "NOLOGIN BYPASSRLS",
}


ROLES = tuple(_ATTRIBUTES)
# What `app` sends as parameters is amounts, titles and names: statement logging must not write them.
_UNLOGGED = ("log_parameter_max_length", "log_parameter_max_length_on_error")


class RoleError(Exception):
    pass


def create_roles(conn, passwords=None):
    """Create the cluster-wide roles. Without passwords they are left unchanged."""
    passwords = passwords or {}
    with conn.transaction():
        for name, attributes in _ATTRIBUTES.items():
            role = sql.Identifier(name)
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [name]).fetchone():
                conn.execute(sql.SQL("CREATE ROLE {}").format(role))
            conn.execute(
                sql.SQL("ALTER ROLE {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION {}").format(
                    role, sql.SQL(attributes)
                )
            )
            if name in passwords:
                # Hashed here, so the server never sees or logs the password itself.
                hashed = conn.pgconn.encrypt_password(passwords[name].encode(), name.encode(), b"scram-sha-256")
                conn.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(role, sql.Literal(hashed.decode())))
        for setting in _UNLOGGED:
            conn.execute(sql.SQL("ALTER ROLE app SET {} = 0").format(sql.Identifier(setting)))
        conn.execute("GRANT resolver TO owner WITH INHERIT FALSE, SET TRUE")
        _check_memberships(conn)


def _check_memberships(conn: psycopg.Connection) -> None:
    """A membership nobody planned can undo every rule above, so stop and name it."""
    rows = conn.execute(
        "SELECT member.rolname, granted.rolname, m.admin_option, m.inherit_option FROM pg_auth_members AS m"
        " JOIN pg_roles AS member ON member.oid = m.member"
        " JOIN pg_roles AS granted ON granted.oid = m.roleid"
        " WHERE member.rolname = ANY(%(roles)s) OR granted.rolname = ANY(%(roles)s) ORDER BY 1, 2, 3, 4",
        {"roles": list(_ATTRIBUTES)},
    ).fetchall()
    extra = []
    for member, granted, has_admin, inherits in rows:
        membership = f"{member} is a member of {granted}"
        if (member, granted) != ("owner", "resolver"):
            extra.append(membership)
            continue
        options = [name for name, is_set in (("ADMIN", has_admin), ("INHERIT", inherits)) if is_set]
        extra.extend(f"{membership} WITH {name} OPTION" for name in options)
    if extra:
        raise RoleError("unexpected role membership, revoke it: " + ", ".join(extra))


def prepare_database(conn):
    """Set up ownership and grants in the connected database."""
    with conn.transaction():
        database = sql.Identifier(conn.info.dbname)
        conn.execute("ALTER SCHEMA public OWNER TO owner")
        conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        conn.execute(sql.SQL("REVOKE TEMPORARY ON DATABASE {} FROM PUBLIC").format(database))
        conn.execute("GRANT USAGE ON SCHEMA public TO app, ticker, resolver, backup")
        for objects in ("TABLES", "SEQUENCES"):
            conn.execute(
                sql.SQL("ALTER DEFAULT PRIVILEGES FOR ROLE owner IN SCHEMA public GRANT SELECT ON {} TO backup").format(
                    sql.SQL(objects)
                )
            )
