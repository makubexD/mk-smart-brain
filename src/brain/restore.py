"""`python -m brain restore`: rebuild an empty PostgreSQL from a backup (spec-operations.md section 4).

It restores and checks, and starts no process. Nothing it says holds a DSN, a password or the path of the key.
"""

import json
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from brain import admin, backup_notices, backup_schedule, config, pg_tools, run_state
from brain.db.checks import check_other_roles, check_roles, check_row_security, relations
from brain.db.roles import RoleError, create_roles
from brain.db.session import connect

_DEFAULT_NUMBERS = {"restore_timeout_seconds": 3600}
# The database every server has: the one being restored does not exist yet.
_SERVER_DATABASE = "postgres"
# The line of `pg_restore --list` that names the dumped database.
_DATABASE_NAME = re.compile(rb"^;\s+dbname: (.*)$", re.MULTILINE)
_DROP_FIRST = "drop the database before trying again"


def run(copy: Path, identity: Path, recovery: bool) -> str:
    """Restore `copy` and check it. Returns a line per table with its rows."""
    settings, passwords = admin.database_config()
    superuser_dsn = settings["superuser_dsn"]
    database = admin.database_of(settings, "superuser_dsn")
    timeout = timedelta(seconds=config.load_numbers(_DEFAULT_NUMBERS, "config.toml")["restore_timeout_seconds"])
    made = backup_schedule.instant_of(copy.name)
    if made is None or not copy.is_file():
        raise admin.AdminError("the file is not there or is not named as a backup")
    if config.is_in_repository(identity.resolve().parent):
        raise admin.AdminError("the key file is inside a git repository")
    # Now, so that a bad one does not stop the command after the data is back.
    state_dir = run_state.directory() if recovery else None
    with _server(superuser_dsn, _SERVER_DATABASE) as server:
        if server.execute("SELECT 1 FROM pg_database WHERE datname = %s", [database]).fetchone():
            raise admin.AdminError("the database already exists: nothing was written")
        others = check_other_roles(server)
        if others:
            raise admin.AdminError(f"{', '.join(others)}: nothing was written")
        _load(server, copy, identity, database, superuser_dsn, timeout)
        try:
            create_roles(server, passwords)
            report = _check(superuser_dsn, database)
        except (psycopg.Error, RoleError) as error:
            raise admin.AdminError(f"the check failed, error={type(error).__name__}; {_DROP_FIRST}") from None
    if state_dir is not None:
        _leave_mark(state_dir, made)
    return "\n".join([*report, "restored"])


def _server(dsn: str, database: str) -> psycopg.Connection:
    try:
        return connect(make_conninfo(dsn, dbname=database))
    except (psycopg.Error, UnicodeError):
        # libpq's message may quote the DSN.
        raise admin.AdminError("could not connect with superuser_dsn") from None


def _load(
    server: psycopg.Connection, copy: Path, identity: Path, database: str, dsn: str, timeout: timedelta
) -> None:
    """Decrypt and `pg_restore`. The plain file is gone when this returns or raises."""
    env = pg_tools.environment(dsn)
    with tempfile.TemporaryDirectory() as directory:
        plain = Path(directory) / "brain.dump"
        pg_tools.run(["age", "-d", "-i", str(identity), "-o", str(plain), str(copy)], env, timeout)
        listing = pg_tools.run(["pg_restore", "--list", str(plain)], env, timeout)
        named = _DATABASE_NAME.search(listing)
        if named is None or named[1] != database.encode():
            raise admin.AdminError("the backup is of a database with another name")
        create_roles(server)
        command = ["pg_restore", "--no-password", "--create", "--exit-on-error", "-d", _SERVER_DATABASE, str(plain)]
        try:
            pg_tools.run(command, env, timeout)
        except pg_tools.ToolError as error:
            raise admin.AdminError(f"{error}; {_DROP_FIRST}") from None


def _check(dsn: str, database: str) -> list[str]:
    with _server(dsn, database) as conn:
        problems = check_roles(conn) + check_other_roles(conn) + check_row_security(conn)
        if problems:
            raise admin.AdminError(f"the check failed: {', '.join(problems)}; {_DROP_FIRST}")
        count = sql.SQL("SELECT count(*) FROM {}")
        return [
            f"{name}: {conn.execute(count.format(sql.Identifier(name))).fetchone()[0]}"
            for name, _kind in relations(conn, "rp")
        ]


def _leave_mark(state_dir: Path, made: datetime) -> None:
    """What makes `bot` tell the owner. Not through `Recorder`, which only logs a write that failed."""
    mark = {backup_notices.BACKUP_AT: made.isoformat()}
    try:
        run_state.path_of(state_dir, backup_notices.RESTORED).write_text(json.dumps(mark), encoding="utf-8")
    except OSError:
        raise admin.AdminError(f"the data is restored but its mark could not be written; {_DROP_FIRST}") from None
