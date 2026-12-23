"""The database roles of spec-accounts.md section 3. Both functions need a superuser connection."""

from psycopg import sql

_ATTRIBUTES = {
    "owner": "LOGIN NOBYPASSRLS",
    "app": "LOGIN NOBYPASSRLS",
    "ticker": "LOGIN BYPASSRLS",
    "backup": "LOGIN BYPASSRLS",
    "resolver": "NOLOGIN BYPASSRLS",
}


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
        conn.execute("GRANT resolver TO owner WITH INHERIT FALSE, SET TRUE")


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
