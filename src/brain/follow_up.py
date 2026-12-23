"""How an open item is followed up: pace, turn, wait and the next reminder (spec-follow-up.md).

Every operation is a pair: `name` opens the user's transaction and `name_in` works inside one.
"""

import uuid
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta

import psycopg

from brain import follow_up_store, items, states
from brain.calendar_store import zone_of
from brain.clock import require_aware
from brain.db.session import as_user, require_user
from brain.errors import NotFound

PACE_UNITS = ("hour", "day")
ON_IGNORE = ("ask", "never", "escalate")
# The longest pace or turn: far beyond any use, and small enough for the date maths.
MAX_EVERY = 1000


def set_pace(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, every: int | None, unit: str | None
) -> None:
    """Remind every so many hours or days. None for both goes back to the default."""
    with as_user(conn, user_id):
        set_pace_in(conn, user_id, item_id, at, every, unit)


def set_pace_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, every: int | None, unit: str | None
) -> None:
    with _changing(conn, user_id, at, item_id):
        if every is not None or unit is not None:
            _check_length(every)
            if unit not in PACE_UNITS:
                raise ValueError("a pace is in hours or days")
        conn.execute(
            "UPDATE follow_up SET pace_every = %s, pace_unit = %s WHERE user_id = %s AND item_id = %s",
            [every, unit, user_id, item_id],
        )


def set_on_ignore(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, on_ignore: str | None
) -> None:
    """What ignoring the reminders leads to. None goes back to asking."""
    with as_user(conn, user_id):
        set_on_ignore_in(conn, user_id, item_id, at, on_ignore)


def set_on_ignore_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, on_ignore: str | None
) -> None:
    with _changing(conn, user_id, at, item_id):
        on_ignore = "ask" if on_ignore is None else on_ignore
        if on_ignore not in ON_IGNORE:
            raise ValueError("unknown way to treat ignored reminders")
        conn.execute(
            "UPDATE follow_up SET on_ignore = %s WHERE user_id = %s AND item_id = %s", [on_ignore, user_id, item_id]
        )


def set_turn(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    turn_days: int | None,
    anchor: date | None = None,
) -> None:
    """Take turns of `turn_days` with the item's `with` person. `anchor` is a day one of the user's turns began,
    today if not given. None for `turn_days` ends the turns.
    """
    with as_user(conn, user_id):
        set_turn_in(conn, user_id, item_id, at, turn_days, anchor)


def set_turn_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    turn_days: int | None,
    anchor: date | None = None,
) -> None:
    with _changing(conn, user_id, at, item_id):
        if turn_days is None:
            if anchor is not None:
                raise ValueError("there are no turns to start")
        else:
            _check_length(turn_days)
            anchor = at.astimezone(zone_of(conn, user_id)).date() if anchor is None else anchor
            # An exact type: datetime is a subclass of date.
            if type(anchor) is not date:
                raise ValueError("not a day")
            query = "SELECT 1 FROM item_person WHERE user_id = %s AND item_id = %s AND role = 'with'"
            if not conn.execute(query, [user_id, item_id]).fetchone():
                raise ValueError("there is nobody to take turns with")
        _save_turn(conn, user_id, item_id, turn_days, anchor)


def swap_turn(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, seen_anchor: date
) -> bool:
    """Swap whose turn it is. Nothing if the turns changed since `seen_anchor` was shown. Whether it changed."""
    with as_user(conn, user_id):
        return swap_turn_in(conn, user_id, item_id, at, seen_anchor)


def swap_turn_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, seen_anchor: date
) -> bool:
    require_aware(at)
    require_user(conn, user_id)
    states.lock_item(conn, user_id, item_id)
    query = "SELECT turn_days, turn_anchor FROM follow_up WHERE user_id = %s AND item_id = %s"
    row = conn.execute(query, [user_id, item_id]).fetchone()
    if not row or row[0] is None or row[1] != seen_anchor:
        return False
    with _changing(conn, user_id, at, item_id):
        _save_turn(conn, user_id, item_id, row[0], seen_anchor + timedelta(days=row[0]))
    return True


def set_wait(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, awaited_id: uuid.UUID | None
) -> None:
    """Do not remind of the item until `awaited_id` is done. None stops waiting."""
    with as_user(conn, user_id):
        set_wait_in(conn, user_id, item_id, at, awaited_id)


def set_wait_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, awaited_id: uuid.UUID | None
) -> None:
    require_aware(at)
    require_user(conn, user_id)
    if awaited_id == item_id:
        raise ValueError("an item cannot wait for itself")
    follow_up_store.lock_waits(conn, user_id)
    # In id order, as every change to two items.
    for locked_id in sorted({item_id, awaited_id} - {None}):
        states.lock_item(conn, user_id, locked_id)
    with _changing(conn, user_id, at, item_id):
        if awaited_id is not None:
            _check_awaited(conn, user_id, item_id, awaited_id)
        conn.execute(
            # A repeated tap keeps the first instant: a completion since then still counts.
            "UPDATE follow_up SET waits_since = CASE WHEN waits_for_item_id = %(awaited)s THEN waits_since"
            " ELSE %(since)s END, waits_for_item_id = %(awaited)s WHERE user_id = %(user)s AND item_id = %(item)s",
            {"awaited": awaited_id, "since": None if awaited_id is None else at, "user": user_id, "item": item_id},
        )


def next_reminder(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> datetime | None:
    """When the item reminds next, or None if nothing is to be sent."""
    with as_user(conn, user_id):
        return next_reminder_in(conn, user_id, item_id)


def next_reminder_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> datetime | None:
    require_user(conn, user_id)
    row = conn.execute(
        "SELECT f.next_fire_at FROM item AS i LEFT JOIN follow_up AS f ON f.user_id = i.user_id AND f.item_id = i.id"
        " WHERE i.user_id = %s AND i.id = %s",
        [user_id, item_id],
    ).fetchone()
    if row is None:
        raise NotFound
    return row[0]


def recompute(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, item_ids: Collection[uuid.UUID] | None = None
) -> None:
    """Write again when the items remind next. None means every open item."""
    with as_user(conn, user_id):
        follow_up_store.recompute_in(conn, user_id, at, item_ids)


@contextmanager
def _changing(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, item_id: uuid.UUID) -> Iterator[None]:
    """`items.changing`, with the follow-up rows locked in order before any of them is written."""
    with items.changing(conn, user_id, at, item_id):
        follow_up_store.lock_rows(conn, user_id, [item_id])
        yield


def _check_length(number: int | None) -> None:
    # An exact type: bool is a subclass of int.
    if type(number) is not int or not 1 <= number <= MAX_EVERY:
        raise ValueError(f"a number from 1 to {MAX_EVERY}")


def _save_turn(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, turn_days: int | None, anchor: date | None
) -> None:
    conn.execute(
        "UPDATE follow_up SET turn_days = %s, turn_anchor = %s WHERE user_id = %s AND item_id = %s",
        [turn_days, anchor, user_id, item_id],
    )


def _check_awaited(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, awaited_id: uuid.UUID) -> None:
    """The awaited item is open, and does not wait, directly or through others, for this one."""
    query = "SELECT state FROM item WHERE user_id = %s AND id = %s"
    if conn.execute(query, [user_id, awaited_id]).fetchone()[0] != "open":
        raise ValueError("only an open item can be waited for")
    query = "SELECT waits_for_item_id FROM follow_up WHERE user_id = %s AND item_id = %s"
    # The wait lock keeps the chain still, and no cycle was ever let in, so it ends.
    while awaited_id is not None:
        if awaited_id == item_id:
            raise ValueError("the items would wait for each other")
        row = conn.execute(query, [user_id, awaited_id]).fetchone()
        awaited_id = row[0] if row else None
