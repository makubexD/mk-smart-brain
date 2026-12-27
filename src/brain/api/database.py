"""One connection for each request, and the work done on it."""

from collections.abc import Callable

import psycopg
from fastapi import Request

from brain.api.settings import ApiSettings
from brain.db.session import connect_as


class Busy(Exception):
    """The database did not get to it: try again."""


def opener(settings: ApiSettings) -> Callable[[], psycopg.Connection]:
    """A function that opens a connection of `app`, with the waits of `settings`."""
    dsn = psycopg.conninfo.make_conninfo(settings.app_dsn, connect_timeout=settings.connect_timeout_seconds)

    def connect() -> psycopg.Connection:
        conn = connect_as(dsn, "app", "app_dsn")
        conn.execute(
            "SELECT set_config('lock_timeout', %s, false), set_config('statement_timeout', %s, false)",
            [
                f"{int(seconds * 1000)}ms"
                for seconds in (settings.lock_timeout_seconds, settings.statement_timeout_seconds)
            ],
        )
        return conn

    return connect


def connection(request: Request) -> psycopg.Connection:
    """The connection of this request, opened at its first use. The app closes it."""
    conn = getattr(request.state, "conn", None)
    if conn is None:
        conn = request.state.conn = request.app.state.connect()
    return conn


def run[T](request: Request, work: Callable[[psycopg.Connection], T]) -> T:
    """What `work` returns. It opens its own transaction, so a deadlock is tried once more."""
    conn = connection(request)
    try:
        return work(conn)
    except psycopg.errors.DeadlockDetected:
        try:
            return work(conn)
        except psycopg.errors.DeadlockDetected:
            raise Busy from None
