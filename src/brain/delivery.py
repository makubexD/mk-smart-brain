"""What `follow-up` queued, on its way into the chat (spec-delivery.md section 3).

It locks `outbox` rows and never an `item` or a `follow_up` row, and writes nothing on either.

Every operation is a pair: `name` opens the user's transaction and `name_in` works inside one. `send_next` is the
sender's own: it commits each message by itself.
"""

import uuid
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta

import psycopg
from psycopg.rows import namedtuple_row

from brain import channel, follow_up_store, messages, outbox_store, pacing, schedule, settings
from brain.calendar_store import load_calendar_in
from brain.clock import Clock, require_aware
from brain.db.session import as_user, require_user

# How long a row is held when no instant is allowed at all: the default cap of the retry delay.
NO_INSTANT_DELAY = timedelta(minutes=30)


def send_next(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    clock: Clock,
    chat: channel.Channel,
    holidays: Mapping[date, str],
) -> channel.Answer | None:
    """Send the user's next message, in one transaction, and return the channel's answer; `None` if nothing was sent.

    At least once: a crash between the send and the commit repeats that message. An answer other than `Sent` leaves
    every row as it was.
    """
    answer = None
    with as_user(conn, user_id):
        if not _can_be_sent_to(conn, user_id, chat) or not _lock_sending(conn, user_id):
            return None
        now = clock.now()
        calendar = load_calendar_in(conn, user_id, now, holidays)
        group = next_group_in(conn, user_id, now, calendar)
        if not group:
            return None
        group, message = _cut_to_fit(conn, user_id, group, now, chat)
        answer = chat.send(user_id, message)
        if not isinstance(answer, channel.Sent):
            raise psycopg.Rollback
        _record_sent(conn, user_id, group, chat.name, answer.provider_message_id, now)
    return answer


def _can_be_sent_to(conn: psycopg.Connection, user_id: uuid.UUID, chat: channel.Channel) -> bool:
    """Not a disabled user, a blocked identity, or a user the channel cannot reach now."""
    refused = (
        "SELECT 1 FROM app_user WHERE id = %(user)s AND status = 'disabled'"
        " UNION ALL SELECT 1 FROM user_identity"
        " WHERE user_id = %(user)s AND channel = %(channel)s AND blocked_at IS NOT NULL"
    )
    if conn.execute(refused, {"user": user_id, "channel": chat.name}).fetchone():
        return False
    return chat.can_send(user_id)


def _lock_sending(conn: psycopg.Connection, user_id: uuid.UUID) -> bool:
    """One worker at a time sends to a user, to the end of its transaction. It does not wait for the other."""
    query = "SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0))"
    return conn.execute(query, [f"send:{user_id}"]).fetchone()[0]


def _cut_to_fit(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    group: list[list],
    now: datetime,
    chat: channel.Channel,
) -> tuple[list[list], channel.Message]:
    """The lines that fit in one message, the newest left for the next. One line, or a check, goes whole."""
    # shortcut: a check is one row, so it is not cut: one too long for the channel is left to its answer.
    if group[0][0].item_id is None:
        return group, messages.new_check(conn, user_id, group[0][0], now)
    lines = [messages.new_line(conn, user_id, rows, now) for rows in group]
    message = messages.message(tuple(lines))
    while len(lines) > 1 and not chat.fits(message):
        lines.pop()
        message = messages.message(tuple(lines))
    return group[: len(lines)], message


def _record_sent(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    group: list[list],
    channel_name: str,
    provider_message_id: str,
    now: datetime,
) -> None:
    message_id = uuid.uuid4()
    conn.execute(
        "INSERT INTO sent_message (id, user_id, channel, provider_message_id, sent_at) VALUES (%s, %s, %s, %s, %s)",
        [message_id, user_id, channel_name, provider_message_id, now],
    )
    # Before these rows become `sent`, so that the earlier message of each item is the one marked (S1).
    outbox_store.mark_stale(conn, user_id, [rows[0].item_id for rows in group if rows[0].item_id], now)
    winners = [messages.winner(rows).id if rows[0].item_id else rows[0].id for rows in group]
    conn.execute(
        "UPDATE outbox SET status = CASE WHEN id = ANY(%s) THEN 'sent' ELSE 'merged' END,"
        " delivered_at = %s, message_id = %s WHERE user_id = %s AND id = ANY(%s)",
        [winners, now, message_id, user_id, [row.id for rows in group for row in rows]],
    )


def next_group(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, calendar: schedule.Calendar
) -> list[list]:
    with as_user(conn, user_id):
        return next_group_in(conn, user_id, at, calendar)


def next_group_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, calendar: schedule.Calendar
) -> list[list]:
    """The rows of the next message to send, a list for each of its lines, the oldest first; empty if there is none.

    Due rows that may not be sent are voided or held back here. The rest stay locked to the end of the transaction.
    """
    require_aware(at)
    require_user(conn, user_id)
    by_item, checks = _lock_due(conn, user_id, at)
    lines = [_sendable(conn, user_id, item_id, rows, at, calendar) for item_id, rows in by_item.items()]
    lines = [rows for rows in lines if rows]
    lines += [[row] for row in checks if _is_check_sendable(conn, user_id, row, at, calendar)]
    if not lines:
        return []
    lines.sort(key=lambda rows: (min(row.scheduled_for for row in rows), rows[0].id))
    if _is_alone(lines[0]):
        return lines[:1]
    limit = settings.registry.value(conn, user_id, "group_max_items")
    return [rows for rows in lines if not _is_alone(rows)][:limit]


def _is_alone(rows: Sequence) -> bool:
    """A question and a morning check are each their own message."""
    return messages.winner(rows).kind == "ask" if rows[0].item_id else True


def _lock_due(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime) -> tuple[dict, list]:
    """Lock every pending row of what has a due one: (rows by item, check rows).

    An item with a row locked elsewhere is left out, for the next pass.
    """
    due = conn.execute(
        "SELECT id, item_id FROM outbox WHERE user_id = %s AND status = 'pending'"
        " AND (next_try_at IS NULL OR next_try_at <= %s)",
        [user_id, at],
    ).fetchall()
    items = list({item_id for _, item_id in due if item_id})
    checks = [row_id for row_id, item_id in due if not item_id]
    wanted = "user_id = %s AND status = 'pending' AND (item_id = ANY(%s) OR id = ANY(%s))"
    params = [user_id, items, checks]
    with conn.cursor(row_factory=namedtuple_row) as cursor:
        locked = cursor.execute(
            f"SELECT * FROM outbox WHERE {wanted} ORDER BY id FOR UPDATE SKIP LOCKED", params
        ).fetchall()
    ids = {row.id for row in locked}
    pending = conn.execute(f"SELECT id, item_id FROM outbox WHERE {wanted}", params)
    busy = {item_id for row_id, item_id in pending if row_id not in ids}
    by_item = {}
    for row in locked:
        if row.item_id and row.item_id not in busy:
            by_item.setdefault(row.item_id, []).append(row)
    return by_item, [row for row in locked if not row.item_id]


def _sendable(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    rows: list,
    at: datetime,
    calendar: schedule.Calendar,
) -> list:
    """The rows of one item that make its line now. Those that never will are voided; all wait out a closed moment."""
    facts = follow_up_store.facts_in(conn, user_id, item_id)
    rules = follow_up_store.rules_in(conn, user_id)
    paused = facts.paused_until and facts.paused_until > at
    if pacing.is_silent(facts) or paused or pacing.is_wait_far_off(facts, calendar, rules, at):
        _void(conn, user_id, rows)
        return []
    clock_rows = {row.id for row in rows if _is_clock_row(facts, row, calendar)}
    my_turn = pacing.is_mine(facts, at.astimezone(calendar.zone).date())
    gone = [
        row
        for row in rows
        # «Mantener» or an edit after the question was queued answers it.
        if (row.kind == "ask" and facts.last_response_at and row.scheduled_for < facts.last_response_at)
        # A one-off's clock time is the user's own, whoever has the turn.
        or not (my_turn or (row.id in clock_rows and not facts.repeat))
    ]
    _void(conn, user_id, gone)
    rows = [row for row in rows if row not in gone]
    if not rows:
        return []
    winner = messages.winner(rows)
    late_after = timedelta(minutes=settings.registry.value(conn, user_id, "late_after_minutes"))
    if winner.id in clock_rows and at - winner.scheduled_for <= late_after:
        return rows
    urgent = pacing.is_urgent(facts, calendar, rules, at)
    if calendar.is_allowed(facts.rules, at, urgent):
        return rows
    _hold(conn, user_id, rows, calendar.next_allowed(facts.rules, at, urgent), at)
    return []


def _is_clock_row(facts: pacing.Facts, row, calendar: schedule.Calendar) -> bool:
    """Whether the row is for a clock time the user gave: it has the wall-clock time of an `at` date."""

    def wall_time(instant: datetime):
        return instant.astimezone(calendar.zone).time()

    return any(dated.at and wall_time(dated.at) == wall_time(row.scheduled_for) for dated in facts.dates.values())


def _is_check_sendable(
    conn: psycopg.Connection, user_id: uuid.UUID, row, at: datetime, calendar: schedule.Calendar
) -> bool:
    """A morning check goes on its own day, if something is still open; only sleep holds it."""
    query = "SELECT day FROM daily_check WHERE user_id = %s AND id = %s"
    day = conn.execute(query, [user_id, row.daily_check_id]).fetchone()[0]
    yesterday = day - timedelta(days=1)
    if day < at.astimezone(calendar.zone).date() or not follow_up_store.yesterday_open_in(
        conn, user_id, yesterday, calendar.zone
    ):
        _void(conn, user_id, [row])
        return False
    if calendar.is_asleep(at):
        _hold(conn, user_id, [row], calendar.next_wake(at), at)
        return False
    return True


def _void(conn: psycopg.Connection, user_id: uuid.UUID, rows: list) -> None:
    conn.execute(
        "UPDATE outbox SET status = 'void' WHERE user_id = %s AND id = ANY(%s)", [user_id, [row.id for row in rows]]
    )


def _hold(conn: psycopg.Connection, user_id: uuid.UUID, rows: list, until: datetime | None, at: datetime) -> None:
    conn.execute(
        "UPDATE outbox SET next_try_at = %s WHERE user_id = %s AND id = ANY(%s)",
        [until or at + NO_INSTANT_DELAY, user_id, [row.id for row in rows]],
    )
