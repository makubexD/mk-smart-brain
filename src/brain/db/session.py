"""The only place that says which user a transaction belongs to (spec-accounts.md section 3)."""

from contextlib import contextmanager

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.pq import TransactionStatus

from brain.config import ConfigError


def connect(dsn):
    """A connection where transactions exist only in explicit blocks."""
    conn = psycopg.connect(dsn, autocommit=True)
    conn.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
    return conn


def check_dsn(dsn: str, key: str) -> None:
    """Raise unless the configured value `key` can be read as a DSN."""
    try:
        conninfo_to_dict(dsn)
    except (psycopg.Error, UnicodeError):
        raise ConfigError(f"{key} is not a valid DSN") from None


def connect_as(dsn: str, role: str, key: str) -> psycopg.Connection:
    """A connection that is `role` and cannot become another: more would be allowed, or rows refused."""
    conn = connect(dsn)
    # The session user too: a superuser that only set the role could reset it.
    if conn.execute("SELECT current_user, session_user").fetchone() != (role, role):
        conn.close()
        raise ConfigError(f"{key} does not connect as {role}")
    return conn


@contextmanager
def as_user(conn, user_id):
    """One transaction in which row security shows the rows of `user_id`."""
    if conn.info.transaction_status != TransactionStatus.IDLE:
        # Inside an outer transaction the setting would outlive this block.
        raise RuntimeError("as_user needs a connection that is not in a transaction")
    with conn.transaction():
        conn.execute("SELECT set_config('app.user_id', %s, true)", [str(user_id)])
        yield conn


def require_user(conn, user_id):
    """Raise unless the open transaction is set to `user_id`: row security would silently hide the rows."""
    row = conn.execute("SELECT current_setting('app.user_id', true) = %s", [str(user_id)]).fetchone()
    if not row[0]:
        raise RuntimeError("call this inside as_user for the same user")
