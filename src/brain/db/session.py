"""The only place that says which user a transaction belongs to (spec-accounts.md section 3)."""

from contextlib import contextmanager

import psycopg
from psycopg.pq import TransactionStatus


def connect(dsn):
    """A connection where transactions exist only in explicit blocks."""
    conn = psycopg.connect(dsn, autocommit=True)
    conn.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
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
