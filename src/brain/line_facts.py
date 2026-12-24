"""What the buttons of a message's lines need to know of their items. Reads only, and takes no lock.

The caller holds the user's transaction (`as_user`).
"""

import uuid
from collections.abc import Iterable
from datetime import date, timedelta

import psycopg
from psycopg.rows import namedtuple_row

from brain import messages, occurrences, pacing, states
from brain.calendar_store import zone_of
from brain.channel import Line, Message
from brain.layout import Facts

_TICK_PREFIX = "tg:tick:"
# The completion of a payment is kept by `ledger` under this prefix, so that of a tick on a bill is.
_PAID_PREFIX = "ledger:"
# A tick that also records the rest of the money is kept by `ledger` under this prefix.
_REST_PREFIX = "ledger:rest:"


def tick_key(outbox_id: uuid.UUID, item_id: uuid.UUID, count: int) -> str:
    """The `request_key` of a morning-check tick."""
    return f"{_tick_prefix(outbox_id, item_id)}{count}"


def facts(
    conn: psycopg.Connection, user_id: uuid.UUID, message: Message
) -> tuple[dict[uuid.UUID, Facts], dict[uuid.UUID, int]]:
    """By item: its facts, and the count of all its completions."""
    found, tick_counts = {}, {}
    for line in message.lines:
        completions = conn.execute(
            "SELECT request_key, undone_at FROM completion WHERE user_id = %s AND item_id = %s",
            [user_id, line.item_id],
        ).fetchall()
        found[line.item_id] = _facts(conn, user_id, line, completions)
        tick_counts[line.item_id] = len(completions)
    return found, tick_counts


def done_count(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> int:
    """The count a done button names."""
    query = "SELECT request_key FROM completion WHERE user_id = %s AND item_id = %s"
    return _count(key for (key,) in conn.execute(query, [user_id, item_id]))


def closing_on(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, check_day: date) -> int:
    """The day a tick of the check of `check_day` closes now, as its button names it."""
    occurrence = occurrences.occurrence_of(conn, user_id, item_id)
    return _closing(conn, user_id, item_id, occurrence, check_day)


def has_tick(conn: psycopg.Connection, user_id: uuid.UUID, key: str) -> bool:
    """Whether this tick was recorded, also one since undone or with the rest of the money."""
    query = "SELECT 1 FROM completion WHERE user_id = %s AND request_key = ANY(%s)"
    return conn.execute(query, [user_id, [key, _PAID_PREFIX + key, _REST_PREFIX + key]]).fetchone() is not None


def completion_count(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> int:
    """The count a tick button names: all the completions, ticks and undone ones included."""
    query = "SELECT count(*) FROM completion WHERE user_id = %s AND item_id = %s"
    return conn.execute(query, [user_id, item_id]).fetchone()[0]


def standing_count(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> int:
    """The completions not undone, ticks included: any payment of a bill adds one."""
    query = "SELECT count(*) FROM completion WHERE user_id = %s AND item_id = %s AND undone_at IS NULL"
    return conn.execute(query, [user_id, item_id]).fetchone()[0]


def ticked_completion(
    conn: psycopg.Connection, user_id: uuid.UUID, outbox_id: uuid.UUID, item_id: uuid.UUID
) -> uuid.UUID | None:
    """The completion that keeps the item ticked on this check, if any."""
    query = "SELECT id, request_key FROM completion WHERE user_id = %s AND item_id = %s AND undone_at IS NULL"
    found = conn.execute(query, [user_id, item_id]).fetchall()
    return next((completion for completion, key in found if _is_tick_of(key, outbox_id, item_id)), None)


def is_bill(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    """A repeating item with money."""
    return occurrences.occurrence_of(conn, user_id, item_id) is not None and _has_money(conn, user_id, item_id)


def _count(keys: Iterable[str]) -> int:
    """Completions, ticks left out and undone ones included."""
    return sum(_TICK_PREFIX not in key for key in keys)


def _has_money(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    query = "SELECT 1 FROM money WHERE user_id = %s AND item_id = %s"
    return conn.execute(query, [user_id, item_id]).fetchone() is not None


def _facts(conn: psycopg.Connection, user_id: uuid.UUID, line: Line, completions: list[tuple]) -> Facts:
    item_id = line.item_id
    follow = conn.execute(
        "SELECT snooze_revision, turn_anchor FROM follow_up WHERE user_id = %s AND item_id = %s", [user_id, item_id]
    ).fetchone()
    revision, turn_anchor = follow or (0, None)
    occurrence = occurrences.occurrence_of(conn, user_id, item_id)
    with conn.cursor(row_factory=namedtuple_row) as cursor:
        row = cursor.execute(
            "SELECT o.*, a.fired_at, c.day AS check_day FROM outbox AS o"
            " LEFT JOIN follow_up_attempt AS a ON a.user_id = o.user_id AND a.id = o.attempt_id"
            " LEFT JOIN daily_check AS c ON c.user_id = o.user_id AND c.id = o.daily_check_id"
            " WHERE o.user_id = %s AND o.id = %s",
            [user_id, line.outbox_id],
        ).fetchone()
    closing, ticked = None, False
    if row and row.check_day:
        closing = _closing(conn, user_id, item_id, occurrence, row.check_day)
        ticked = any(_is_tick_of(key, row.id, item_id) and not undone for key, undone in completions)
    return Facts(
        count=_count(key for key, _ in completions),
        revision=revision,
        day=occurrence.day.toordinal() if occurrence else 0,
        repeats=occurrence is not None,
        bill=occurrence is not None and _has_money(conn, user_id, item_id),
        turn_anchor=turn_anchor,
        completion_id=_undoable(conn, user_id, row) if row and row.fired_at else None,
        closing=closing,
        ticked=ticked,
    )


def _closing(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    occurrence: occurrences.Occurrence | None,
    check_day: date,
) -> int:
    """The ordinal of the day a tick of the check of `check_day` closes; 0 for an item with no date."""
    if occurrence:
        # A `date` repeat that «Otra fecha» moved to another day of its own slot closes the same date, so an old tick
        # is still taken.
        yesterday = check_day - timedelta(days=1)
        return states.closing_of(conn, user_id, item_id, occurrence, yesterday, check_day).toordinal()
    dates = occurrences.dates_of(conn, user_id, item_id)
    role = next((role for role in occurrences.ROLES if role in dates), None)
    return pacing.day_of(dates[role], zone_of(conn, user_id)).toordinal() if role else 0


def _undoable(conn: psycopg.Connection, user_id: uuid.UUID, row) -> uuid.UUID | None:
    """The completion an undo takes back: the latest that made the row done, a tick only if there is no other."""
    done_by = messages.done_by(conn, user_id, row, row.fired_at)
    others = [completion for completion in done_by if _TICK_PREFIX not in completion[1]]
    return (others or done_by)[-1][0] if done_by else None


def _is_tick_of(key: str, outbox_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    prefix = _tick_prefix(outbox_id, item_id)
    return key.startswith((prefix, _PAID_PREFIX + prefix, _REST_PREFIX + prefix))


def _tick_prefix(outbox_id: uuid.UUID, item_id: uuid.UUID) -> str:
    return f"{_TICK_PREFIX}{outbox_id}:{item_id}:"
