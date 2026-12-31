"""What `follow-up` queued, on its way into the chat (spec-delivery.md section 3).

It locks `outbox` rows and never an `item` or a `follow_up` row, and writes nothing on either.

Every operation is a pair: `name` opens the user's transaction and `name_in` works inside one. `send_next` is the
sender's own: it commits each message by itself.
"""

import logging
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import psycopg
from psycopg.rows import class_row, namedtuple_row

from brain import channel, follow_up_store, messages, outbox_store, pacing, schedule, settings
from brain.calendar_store import load_calendar_in
from brain.clock import Clock, require_aware
from brain.db.session import as_user, require_user
from brain.errors import NotFound

# How long a row is held when no instant is allowed at all: the default cap of the retry delay.
NO_INSTANT_DELAY = timedelta(minutes=30)
# The `error_code` of a row whose send was answered with `channel.Wait`.
_WAIT_CODE = "429"
# Past this many doublings any delay is over the cap, and the multiplication would overflow.
MAX_DOUBLINGS = 20
# A message that still cannot be edited after this long is left as it reads.
EDIT_GIVE_UP = timedelta(hours=24)
# The most rows a list of pending or failed messages holds.
LIST_LIMIT = 100

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Retry:
    """The delay after a first failure, doubled for each one after it, up to `cap`."""

    first: timedelta
    cap: timedelta

    def delay(self, earlier_tries: int) -> timedelta:
        return min(self.first * 2 ** min(earlier_tries, MAX_DOUBLINGS), self.cap)


@dataclass(frozen=True)
class Outcome:
    """What one send or edit did: the caller goes on after `Sent`."""

    answer: channel.Answer | None = None  # None: the channel was not called
    retry_at: datetime | None = None  # after a `Wait`: nothing goes to the user before it
    rejected_lines: tuple[tuple[uuid.UUID, ...], ...] = ()  # the rows of each line of a rejected group


@dataclass(frozen=True)
class Queued:
    """A message not delivered: waiting to go, or failed."""

    id: uuid.UUID
    item_id: uuid.UUID | None  # None: a morning check
    kind: str
    scheduled_for: datetime
    tries: int
    next_try_at: datetime | None
    error_code: str | None


def pending(conn: psycopg.Connection, user_id: uuid.UUID) -> list[Queued]:
    with as_user(conn, user_id):
        return pending_in(conn, user_id)


def pending_in(conn: psycopg.Connection, user_id: uuid.UUID) -> list[Queued]:
    """What waits to be sent, the oldest first."""
    return _queued(conn, user_id, "pending")


def failed(conn: psycopg.Connection, user_id: uuid.UUID) -> list[Queued]:
    with as_user(conn, user_id):
        return failed_in(conn, user_id)


def failed_in(conn: psycopg.Connection, user_id: uuid.UUID) -> list[Queued]:
    """What the channel would not take, the oldest first. Nothing about an item that is no longer open."""
    return _queued(conn, user_id, "failed")


def _queued(conn: psycopg.Connection, user_id: uuid.UUID, status: str) -> list[Queued]:
    require_user(conn, user_id)
    with conn.cursor(row_factory=class_row(Queued)) as cursor:
        return cursor.execute(
            "SELECT id, item_id, kind, scheduled_for, tries, next_try_at, error_code FROM outbox"
            " WHERE user_id = %s AND status = %s"
            # A closed item's failed message is of no use; one of no item, the morning check's, stays.
            " AND (status <> 'failed' OR item_id IS NULL OR EXISTS (SELECT FROM item AS i"
            " WHERE i.user_id = outbox.user_id AND i.id = outbox.item_id AND i.state = 'open'))"
            " ORDER BY scheduled_for, id LIMIT %s",
            [user_id, status, LIST_LIMIT],
        ).fetchall()


def retry(conn: psycopg.Connection, user_id: uuid.UUID, outbox_id: uuid.UUID, at: datetime) -> bool:
    with as_user(conn, user_id):
        return retry_in(conn, user_id, outbox_id, at)


def retry_in(conn: psycopg.Connection, user_id: uuid.UUID, outbox_id: uuid.UUID, at: datetime) -> bool:
    """Queue a failed message again, checked as any other at its send. Whether it changed."""
    require_aware(at)
    require_user(conn, user_id)
    query = "SELECT status FROM outbox WHERE user_id = %s AND id = %s FOR UPDATE"
    found = conn.execute(query, [user_id, outbox_id]).fetchone()
    if not found:
        raise NotFound("no such message")
    if found[0] != "failed":
        return False
    conn.execute(
        "UPDATE outbox SET status = 'pending', tries = 0, next_try_at = NULL, error_code = NULL"
        " WHERE user_id = %s AND id = %s",
        [user_id, outbox_id],
    )
    return True


def send_next(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    clock: Clock,
    chat: channel.Channel,
    holidays: Mapping[date, str],
    retry: Retry,
) -> Outcome:
    """Send the user's next message, in one transaction.

    At least once: a crash between the send and the commit repeats that message. A rejected group commits nothing:
    the caller sends its lines one by one with `send_single`.
    """
    outcome = Outcome()
    with as_user(conn, user_id):
        if not _can_be_sent_to(conn, user_id, chat) or not _lock_sending(conn, user_id):
            return outcome
        now = clock.now()
        calendar = load_calendar_in(conn, user_id, now, holidays)
        group = next_group_in(conn, user_id, now, calendar)
        if group:
            outcome = _send(conn, user_id, chat, group, now, retry)
        if outcome.rejected_lines:
            raise psycopg.Rollback
    return outcome


def send_single(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    clock: Clock,
    chat: channel.Channel,
    holidays: Mapping[date, str],
    outbox_ids: Collection[uuid.UUID],
    retry: Retry,
) -> Outcome:
    """Send one line of a rejected group on its own, checked again: the locks of the group are gone."""
    with as_user(conn, user_id):
        if not _can_be_sent_to(conn, user_id, chat) or not _lock_sending(conn, user_id):
            return Outcome()
        now = clock.now()
        calendar = load_calendar_in(conn, user_id, now, holidays)
        line = _lock_line(conn, user_id, outbox_ids, now, calendar)
        return _send(conn, user_id, chat, [line], now, retry) if line else Outcome()


def edit_next(conn: psycopg.Connection, user_id: uuid.UUID, clock: Clock, chat: channel.Channel) -> Outcome:
    """Edit the user's message marked the longest, in one transaction. No row's `status` changes.

    The caller goes on after `Sent` and `Rejected`. Any other answer keeps the mark, up to `EDIT_GIVE_UP`.
    """
    with as_user(conn, user_id):
        if not _can_be_sent_to(conn, user_id, chat) or not _lock_sending(conn, user_id):
            return Outcome()
        now = clock.now()
        marked = _lock_marked(conn, user_id, chat.name)
        if not marked:
            return Outcome()
        message_id, provider_message_id, ids = marked
        message = messages.of_sent(conn, user_id, message_id, now)
        answer = _answer_of(lambda: chat.edit(user_id, provider_message_id, message))
        retry_at = None
        match answer:
            case channel.Sent():
                _unmark(conn, user_id, ids)
            case channel.Rejected():
                _unmark(conn, user_id, ids)
                log.warning("edit rejected: user %s, rows %s, code %s", user_id, ids, answer.code)
            case channel.Wait():
                retry_at = _wait(conn, user_id, answer, now)
            case channel.Blocked():
                _block(conn, user_id, chat.name, now)
            case channel.Transient() | channel.Misconfigured():
                log.warning("edit failed: user %s, rows %s, code %s", user_id, ids, answer.code)
        if not isinstance(answer, channel.Sent | channel.Rejected):
            _give_up_old_marks(conn, user_id, ids, now)
    return Outcome(answer, retry_at=retry_at)


def _lock_marked(
    conn: psycopg.Connection, user_id: uuid.UUID, channel_name: str
) -> tuple[uuid.UUID, str, list[uuid.UUID]] | None:
    """Lock the marked rows of one message: (message id, the channel's id of it, row ids)."""
    found = conn.execute(
        "SELECT s.id, s.provider_message_id FROM outbox AS o"
        " JOIN sent_message AS s ON s.user_id = o.user_id AND s.id = o.message_id"
        " WHERE o.user_id = %s AND o.stale_at IS NOT NULL AND s.channel = %s ORDER BY o.stale_at, o.id LIMIT 1",
        [user_id, channel_name],
    ).fetchone()
    if not found:
        return None
    message_id, provider_message_id = found
    rows = conn.execute(
        "SELECT id FROM outbox WHERE user_id = %s AND message_id = %s AND stale_at IS NOT NULL ORDER BY id FOR UPDATE",
        [user_id, message_id],
    ).fetchall()
    return message_id, provider_message_id, [row_id for (row_id,) in rows]


def _unmark(conn: psycopg.Connection, user_id: uuid.UUID, ids: list[uuid.UUID]) -> None:
    conn.execute("UPDATE outbox SET stale_at = NULL WHERE user_id = %s AND id = ANY(%s)", [user_id, ids])


def _give_up_old_marks(conn: psycopg.Connection, user_id: uuid.UUID, ids: list[uuid.UUID], now: datetime) -> None:
    given_up = conn.execute(
        "UPDATE outbox SET stale_at = NULL WHERE user_id = %s AND id = ANY(%s) AND stale_at <= %s RETURNING id",
        [user_id, ids, now - EDIT_GIVE_UP],
    ).fetchall()
    if given_up:
        log.warning("edit given up: user %s, rows %s", user_id, [row_id for (row_id,) in given_up])


def _send(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    chat: channel.Channel,
    group: list[list],
    now: datetime,
    retry: Retry,
) -> Outcome:
    """Send these locked lines as one message and record what the channel answered (spec-delivery.md section 4)."""
    group, message = _cut_to_fit(conn, user_id, group, now, chat)
    rows = [row for line in group for row in line]
    ids = [row.id for row in rows]
    answer = _answer_of(lambda: chat.send(user_id, message))
    match answer:
        case channel.Sent():
            _record_sent(conn, user_id, group, chat.name, answer.provider_message_id, now)
        case channel.Wait():
            retry_at = _wait(conn, user_id, answer, now)
            # These rows only: the others are held too, and no try of theirs failed.
            query = "UPDATE outbox SET error_code = %s WHERE user_id = %s AND id = ANY(%s)"
            conn.execute(query, [_WAIT_CODE, user_id, ids])
            return Outcome(answer, retry_at=retry_at)
        case channel.Transient():
            _back_off(conn, user_id, rows, answer.code, now, retry)
            log.warning("send failed: user %s, rows %s, code %s", user_id, ids, answer.code)
        case channel.Misconfigured():
            query = "UPDATE outbox SET error_code = %s WHERE user_id = %s AND id = ANY(%s)"
            conn.execute(query, [answer.code, user_id, ids])
            log.error("channel misconfigured: user %s, code %s", user_id, answer.code)
        case channel.Blocked():
            _block(conn, user_id, chat.name, now)
        case channel.Rejected():
            log.warning("rejected: user %s, rows %s, code %s", user_id, ids, answer.code)
            if len(group) > 1:
                return Outcome(answer, rejected_lines=tuple(tuple(row.id for row in line) for line in group))
            _fail(conn, user_id, group[0], answer.code)
    return Outcome(answer)


def _wait(conn: psycopg.Connection, user_id: uuid.UUID, answer: channel.Wait, now: datetime) -> datetime:
    """Hold the user's rows for as long as the channel asked, and return the instant."""
    retry_at = now + timedelta(seconds=answer.retry_after)
    _hold_all(conn, user_id, retry_at)
    log.warning("told to wait: user %s, %s seconds", user_id, answer.retry_after)
    return retry_at


def _block(conn: psycopg.Connection, user_id: uuid.UUID, channel_name: str, now: datetime) -> None:
    query = "UPDATE user_identity SET blocked_at = %s WHERE user_id = %s AND channel = %s"
    conn.execute(query, [now, user_id, channel_name])
    log.warning("blocked by the user %s", user_id)


def _answer_of(call: Callable[[], channel.Answer]) -> channel.Answer:
    """The channel's answer. An adapter that raises is tried again, as after a network failure."""
    try:
        return call()
    except Exception as err:  # noqa: BLE001 (the adapter is a boundary: whatever it raises keeps the rows)
        # The class name only: the text of the error may quote the message.
        return channel.Transient(type(err).__name__)


def _lock_line(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    outbox_ids: Collection[uuid.UUID],
    at: datetime,
    calendar: schedule.Calendar,
) -> list:
    """Lock the rows of a line still pending and check them again; empty if none of it is to be sent now."""
    wanted = "user_id = %s AND status = 'pending' AND id = ANY(%s)"
    params = [user_id, list(outbox_ids)]
    with conn.cursor(row_factory=namedtuple_row) as cursor:
        rows = cursor.execute(
            f"SELECT * FROM outbox WHERE {wanted} ORDER BY id FOR UPDATE SKIP LOCKED",  # noqa: S608  the condition is written here
            params,
        ).fetchall()
    # A row locked elsewhere leaves the whole line for the next pass.
    if len(rows) != len(conn.execute(f"SELECT id FROM outbox WHERE {wanted}", params).fetchall()) or not rows:  # noqa: S608  the condition is written here
        return []
    if rows[0].item_id:
        return _sendable(conn, user_id, rows[0].item_id, rows, at, calendar)
    return rows if _is_check_sendable(conn, user_id, rows[0], at, calendar) else []


def _hold_all(conn: psycopg.Connection, user_id: uuid.UUID, until: datetime) -> None:
    """Hold every pending row of the user. One locked elsewhere is being voided: waiting for it could deadlock."""
    conn.execute(
        "UPDATE outbox SET next_try_at = %s WHERE user_id = %s AND id IN ("
        "SELECT id FROM outbox WHERE user_id = %s AND status = 'pending' ORDER BY id FOR UPDATE SKIP LOCKED)",
        [until, user_id, user_id],
    )


def _back_off(conn: psycopg.Connection, user_id: uuid.UUID, rows: list, code: str, now: datetime, retry: Retry) -> None:
    """Count the failure and hold the rows. One delay for the whole message, so that it goes together again."""
    until = now + retry.delay(max(row.tries for row in rows))
    conn.execute(
        "UPDATE outbox SET tries = tries + 1, next_try_at = %s, error_code = %s WHERE user_id = %s AND id = ANY(%s)",
        [until, code, user_id, [row.id for row in rows]],
    )


def _fail(conn: psycopg.Connection, user_id: uuid.UUID, rows: list, code: str) -> None:
    """A line the channel will not take: its row is `failed`, those merged into it go with it."""
    winner_id = _winner_id(rows)
    conn.execute(
        "UPDATE outbox SET status = CASE WHEN id = %(winner)s THEN 'failed' ELSE 'void' END,"
        " error_code = CASE WHEN id = %(winner)s THEN %(code)s END WHERE user_id = %(user)s AND id = ANY(%(ids)s)",
        {"winner": winner_id, "code": code, "user": user_id, "ids": [row.id for row in rows]},
    )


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


def _winner_id(rows: Sequence) -> uuid.UUID:
    """The row of a line that is sent. A check is one row."""
    return messages.winner(rows).id if rows[0].item_id else rows[0].id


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
    winners = [_winner_id(rows) for rows in group]
    conn.execute(
        "UPDATE outbox SET status = CASE WHEN id = ANY(%s) THEN 'sent' ELSE 'merged' END,"
        " delivered_at = %s, message_id = %s, error_code = NULL WHERE user_id = %s AND id = ANY(%s)",
        [winners, now, message_id, user_id, [row.id for rows in group for row in rows]],
    )


def next_group(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, calendar: schedule.Calendar) -> list[list]:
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
    lines.sort(key=messages.line_order)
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
            f"SELECT * FROM outbox WHERE {wanted} ORDER BY id FOR UPDATE SKIP LOCKED",  # noqa: S608  the condition is written here
            params,
        ).fetchall()
    ids = {row.id for row in locked}
    pending = conn.execute(f"SELECT id, item_id FROM outbox WHERE {wanted}", params)  # noqa: S608  the condition is written here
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
    late_after = timedelta(minutes=settings.registry.value(conn, user_id, "late_after_minutes"))
    # «1 hora» sent on time: the user asked for that instant, also in another person's turn.
    exact_rows = {
        row.id
        for row in rows
        if facts.paused_exact and row.scheduled_for == facts.paused_until and at - row.scheduled_for <= late_after
    }
    clock_rows = exact_rows | {row.id for row in rows if _is_clock_row(facts, row, calendar)}
    my_turn = pacing.is_mine(facts, at.astimezone(calendar.zone).date())
    gone = [
        row
        for row in rows
        # «Mantener» or an edit after the question was queued answers it.
        if (row.kind == "ask" and facts.last_response_at and row.scheduled_for < facts.last_response_at)
        # A one-off's clock time is the user's own, whoever has the turn.
        or not (my_turn or row.id in exact_rows or (row.id in clock_rows and not facts.repeat))
    ]
    _void(conn, user_id, gone)
    rows = [row for row in rows if row not in gone]
    if not rows:
        return []
    winner = messages.winner(rows)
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
    """Held for the calendar. `error_code` means that the last try failed, and this is no try."""
    conn.execute(
        "UPDATE outbox SET next_try_at = %s, error_code = NULL WHERE user_id = %s AND id = ANY(%s)",
        [until or at + NO_INSTANT_DELAY, user_id, [row.id for row in rows]],
    )
