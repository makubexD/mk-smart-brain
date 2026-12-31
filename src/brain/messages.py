"""The message structure built from a user's outbox rows (spec-delivery.md section 3). No words and no channel.

Rows are read from `outbox` whole, with their columns by name. Nothing here locks: the caller holds what it needs.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import psycopg
from psycopg.rows import namedtuple_row

from brain import contact_links, follow_up, follow_up_store, occurrences, settings
from brain.calendar_store import zone_of
from brain.channel import Line, Link, Message
from brain.clock import require_aware
from brain.db.session import require_user

# The row of an item that is sent: the first of these, then the newest.
_KINDS = ("ask", "reminder", "turn")


@dataclass(frozen=True)
class Contact:
    person_id: uuid.UUID
    role: str
    name: str = field(repr=False)  # names, phones and usernames stay out of logs
    phone: str | None = field(repr=False)
    telegram_username: str | None = field(repr=False)


def _declare(key: str, kind: str, default: object, validate) -> None:
    settings.registry.declare(settings.Setting(key, kind, default, "delivery", validate))


_declare("late_after_minutes", "int", 15, lambda value: 1 <= value <= 10080)
_declare("group_max_items", "int", 8, lambda value: 1 <= value <= 20)
_declare("line_max_chars", "int", 200, lambda value: 20 <= value <= 1000)
_declare("default_country_code", "str", "51", lambda value: re.fullmatch(r"[0-9]{1,3}", value) is not None)


def winner(rows: Sequence):
    """Of the rows of one item, the one that is sent."""
    return min(rows, key=lambda row: (_KINDS.index(row.kind), -row.scheduled_for.timestamp()))


def line_order(rows: Sequence) -> tuple:
    """The sort key of a line, by its rows: the same when a message is sent and when it is edited."""
    return min(row.scheduled_for for row in rows), rows[0].item_id or rows[0].id


def new_line(conn: psycopg.Connection, user_id: uuid.UUID, rows: Sequence, now: datetime) -> Line:
    """The line of one item about to be sent, from its rows."""
    require_aware(now)
    require_user(conn, user_id)
    row = winner(rows)
    return _line(conn, user_id, row.item_id, row, rows, now, now, row.kind, "live")


def new_check(conn: psycopg.Connection, user_id: uuid.UUID, row, now: datetime) -> Message:
    """The morning check about to be sent: what was left open the day before its own. No lines if nothing was."""
    require_aware(now)
    require_user(conn, user_id)
    query = "SELECT day FROM daily_check WHERE user_id = %s AND id = %s"
    day = conn.execute(query, [user_id, row.daily_check_id]).fetchone()[0]
    left = follow_up_store.yesterday_open_in(conn, user_id, day - timedelta(days=1), zone_of(conn, user_id))
    return message(tuple(_line(conn, user_id, item_id, row, [row], now, now, "check", "live") for item_id in left))


def of_sent(conn: psycopg.Connection, user_id: uuid.UUID, message_id: uuid.UUID, now: datetime) -> Message:
    """A message of items already sent, as it should read now. A morning check is never rebuilt."""
    require_aware(now)
    require_user(conn, user_id)
    with conn.cursor(row_factory=namedtuple_row) as cursor:
        rows = cursor.execute(
            "SELECT * FROM outbox WHERE user_id = %s AND message_id = %s AND item_id IS NOT NULL"
            " AND status IN ('sent', 'merged')",
            [user_id, message_id],
        ).fetchall()
    by_item = {}
    for row in rows:
        by_item.setdefault(row.item_id, []).append(row)
    lines = []
    for of_item in sorted(by_item.values(), key=line_order):
        item_id = of_item[0].item_id
        row = next((row for row in of_item if row.status == "sent"), None) or winner(of_item)
        state = _state(conn, user_id, row, now)
        lines.append(_line(conn, user_id, item_id, row, of_item, row.delivered_at, now, row.kind, state))
    return message(tuple(lines))


def message(lines: tuple[Line, ...]) -> Message:
    """The message of these lines. An `ask` and a check are each alone."""
    kinds = {line.kind for line in lines}
    kind = next((kind for kind in ("check", "ask", "reminder") if kind in kinds), "turn")
    snooze_all = len(lines) > 1 and any(line.state == "live" for line in lines)
    return Message(kind, lines, snooze_all)


def _line(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    row,
    rows: Sequence,
    sent_at: datetime,
    now: datetime,
    kind: str,
    state: str,
) -> Line:
    """`sent_at` is what lateness is measured from; `now` is what is owed."""
    query = "SELECT title, is_private FROM item WHERE user_id = %s AND id = %s"
    title, private = conn.execute(query, [user_id, item_id]).fetchone()
    limit = settings.registry.value(conn, user_id, "line_max_chars")
    if len(title) > limit:
        title = title[: limit - 1] + "…"
    oldest = min(each.scheduled_for for each in rows)
    late_after = timedelta(minutes=settings.registry.value(conn, user_id, "late_after_minutes"))
    again_at, again_year = _again(conn, user_id, item_id, now) if state == "snoozed" else (None, 0)
    return Line(
        item_id,
        row.id,
        kind,
        title,
        state,
        oldest if sent_at - oldest > late_after else None,
        len(rows) + sum(each.skipped for each in rows),
        occurrences.unpaid_dates(conn, user_id, item_id, now),
        _links(conn, user_id, item_id, title, private),
        again_at,
        again_year,
    )


def _again(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, now: datetime
) -> tuple[datetime | None, int]:
    """The next reminder of the item, after work hours and sleep, and the year it is for the user."""
    again_at = follow_up.next_reminder_in(conn, user_id, item_id)
    if not again_at:
        return None, 0
    zone = zone_of(conn, user_id)
    return again_at.astimezone(zone), now.astimezone(zone).year


def contacts_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> list[Contact]:
    """The people of an item and how to reach them, by role."""
    require_user(conn, user_id)
    rows = conn.execute(
        "SELECT l.person_id, l.role, p.name, p.phone, p.telegram_username FROM item_person AS l"
        " JOIN person AS p ON p.user_id = l.user_id AND p.id = l.person_id"
        " WHERE l.user_id = %s AND l.item_id = %s ORDER BY l.role, l.person_id",
        [user_id, item_id],
    ).fetchall()
    return [Contact(*row) for row in rows]


def links_of(
    conn: psycopg.Connection, user_id: uuid.UUID, contacts: Sequence[Contact], title: str, private: bool
) -> list[tuple[Link, ...]]:
    """The links of each contact, in their order."""
    if not contacts:
        return []
    code = settings.registry.value(conn, user_id, "default_country_code")
    return [
        contact_links.links(each.role, title, each.phone, each.telegram_username, code, private) for each in contacts
    ]


def _links(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, title: str, private: bool
) -> tuple[Link, ...]:
    found = links_of(conn, user_id, contacts_in(conn, user_id, item_id), title, private)
    return tuple(dict.fromkeys(link for each in found for link in each))


def _state(conn: psycopg.Connection, user_id: uuid.UUID, row, now: datetime) -> str:
    """What became of the item since this row was sent; nothing of it is stored."""
    if superseded(conn, user_id, row.item_id, row.delivered_at):
        return "below"
    state, fired_at, skipped_at, paused_until = conn.execute(
        "SELECT i.state, a.fired_at, f.skipped_at, f.paused_until FROM item AS i"
        " JOIN follow_up AS f ON f.user_id = i.user_id AND f.item_id = i.id"
        " JOIN follow_up_attempt AS a ON a.user_id = i.user_id AND a.id = %s"
        " WHERE i.user_id = %s AND i.id = %s",
        [row.attempt_id, user_id, row.item_id],
    ).fetchone()
    if state == "dropped":
        return "dropped"
    if state == "done" or done_by(conn, user_id, row, fired_at):
        return "done"
    if skipped_at and skipped_at >= fired_at:
        return "skipped"
    return "snoozed" if paused_until and paused_until > now else "live"


def superseded(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, delivered_at: datetime) -> bool:
    """Whether a later reminder of the item was sent than the one delivered at `delivered_at`."""
    query = "SELECT 1 FROM outbox WHERE user_id = %s AND item_id = %s AND status = 'sent' AND delivered_at > %s"
    return conn.execute(query, [user_id, item_id, delivered_at]).fetchone() is not None


def done_by(conn: psycopg.Connection, user_id: uuid.UUID, row, fired_at: datetime) -> list[tuple[uuid.UUID, str]]:
    """The completions, by id and request key, recorded since the row fired that are of what it was about.
    Oldest first. A row with any is done.

    A done of an occurrence says nothing about a row scheduled from the day the next one began.
    """
    return done_since(conn, user_id, row.item_id, row.scheduled_for, fired_at)


def done_since(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, about: datetime, since: datetime
) -> list[tuple[uuid.UUID, str]]:
    """As `done_by`, of what was about the instant `about`."""
    ids = follow_up_store.closing_in(conn, user_id, item_id, about, since)
    query = "SELECT id, request_key FROM completion WHERE user_id = %s AND id = ANY(%s)"
    keys = dict(conn.execute(query, [user_id, ids]).fetchall())
    return [(completion_id, keys[completion_id]) for completion_id in ids]
