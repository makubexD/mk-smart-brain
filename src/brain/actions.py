"""The rules of a change to an item that the bot and the API share. It words nothing."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

import psycopg

from brain import follow_up_store, lists, outbox_store, states
from brain.clock import require_aware
from brain.errors import Stale


def lock_for_change(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    *,
    other_id: uuid.UUID | None = None,
    waits: bool = False,
    adding: bool = False,
    schedule: bool = False,
    version: datetime | None = None,
) -> None:
    """Take every lock of a change, held to the end of the caller's `as_user` transaction.

    `waits` also locks the items that wait for this one, `adding` is for a body that calls `take_in` and `schedule`
    for one that sets a trip choice: those two locks come before any item lock, or the bot can deadlock with us.
    """
    if adding:
        lists.take_turns_adding(conn, user_id)
    if schedule:
        follow_up_store.schedule_lock(conn, user_id)
    waiting: list[uuid.UUID] = []
    if waits:
        follow_up_store.lock_waits(conn, user_id)
        query = "SELECT item_id FROM follow_up WHERE user_id = %s AND waits_for_item_id = %s"
        waiting = [row for (row,) in conn.execute(query, [user_id, item_id]).fetchall()]
    # In id order, so two changes to the same items cannot deadlock.
    for locked_id in sorted({item_id, other_id, *waiting} - {None}):
        states.lock_item(conn, user_id, locked_id)
    if version is not None:
        query = "SELECT updated_at FROM item WHERE user_id = %s AND id = %s"
        if conn.execute(query, [user_id, item_id]).fetchone()[0] != version:
            raise Stale


@contextmanager
def changing_item(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    *,
    other_id: uuid.UUID | None = None,
    waits: bool = False,
    adding: bool = False,
    schedule: bool = False,
    version: datetime | None = None,
) -> Iterator[None]:
    """`lock_for_change`, then the body in a savepoint, then the item's sent message marked for editing."""
    require_aware(at)
    lock_for_change(
        conn,
        user_id,
        item_id,
        other_id=other_id,
        waits=waits,
        adding=adding,
        schedule=schedule,
        version=version,
    )
    with conn.transaction():
        yield
        # Last, as `outbox` rows are locked last.
        outbox_store.mark_stale(conn, user_id, [item_id], at)
