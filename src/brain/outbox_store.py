"""What another module's transaction does to the outbox (spec-delivery.md section 3).

`outbox` rows are locked last, the pending ones before the sent ones, each set by id: call `void_pending` before
`mark_stale`. Every query filters by the user.
"""

import uuid
from collections.abc import Collection
from datetime import datetime

import psycopg

from brain.clock import require_aware
from brain.db.session import require_user


def void_pending(conn: psycopg.Connection, user_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> None:
    """The items' messages not sent yet will not be sent. It waits for a send in progress."""
    require_user(conn, user_id)
    rows = conn.execute(
        "SELECT id FROM outbox WHERE user_id = %s AND item_id = ANY(%s) AND status = 'pending' ORDER BY id FOR UPDATE",
        [user_id, list(item_ids)],
    ).fetchall()
    conn.execute(
        "UPDATE outbox SET status = 'void' WHERE user_id = %s AND id = ANY(%s)", [user_id, [row for (row,) in rows]]
    )


def mark_stale(conn: psycopg.Connection, user_id: uuid.UUID, item_ids: Collection[uuid.UUID], at: datetime) -> None:
    """Mark for editing the latest message sent with each item. The earlier ones already point down.

    A statement of its own, after `void_pending`, so it sees a send that has just committed.
    """
    require_aware(at)
    require_user(conn, user_id)
    rows = conn.execute(
        "SELECT id FROM outbox WHERE user_id = %(user)s AND id IN ("
        "SELECT DISTINCT ON (item_id) id FROM outbox"
        " WHERE user_id = %(user)s AND item_id = ANY(%(items)s) AND status = 'sent'"
        " ORDER BY item_id, delivered_at DESC NULLS LAST, id"
        ") ORDER BY id FOR UPDATE",
        {"user": user_id, "items": list(item_ids)},
    ).fetchall()
    conn.execute(
        "UPDATE outbox SET stale_at = %s WHERE user_id = %s AND id = ANY(%s)", [at, user_id, [row for (row,) in rows]]
    )
