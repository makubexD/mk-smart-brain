"""One connection for each request, and the work done on it."""

from collections.abc import Callable

import psycopg
from fastapi import Request

from brain.api.settings import ApiSettings
from brain.db.session import connect_as


class Busy(Exception):
    """The database did not get to it: try again. Its text is the reason, which is logged."""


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
    """The connection of this request, opened at its first use. The app closes it and frees its slot."""
    conn = getattr(request.state, "conn", None)
    if conn is None:
        # Never waits: waiters would hold the worker threads that the holders of a slot need to finish.
        if not request.app.state.slots.acquire(blocking=False):
            raise Busy("no free connection slot")
        try:
            conn = request.state.conn = request.app.state.connect()
        except BaseException:
            request.app.state.slots.release()
            raise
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
            raise Busy("deadlock twice") from None
