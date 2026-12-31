"""The follow-up of items as stored, and when each reminds next (spec-follow-up.md). The rules are in `pacing`.

`ticker` bypasses row security, so every query here filters by the user.
"""

import functools
import logging
import uuid
from collections.abc import Collection, Iterator, Mapping
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import namedtuple_row

from brain import holidays, outbox_store, pacing, schedule, settings
from brain.calendar_store import item_rules_in, load_calendar_in, zone_of
from brain.clock import require_aware
from brain.db.session import require_user
from brain.repeats import Repeat

log = logging.getLogger(__name__)

_DEFAULTS = pacing.Settings()
# The settings that `pacing.Settings` holds, by their key.
_PACING_KEYS = (
    "due_lead_days",
    "undated_every_days",
    "ask_after_days",
    "ask_again_days",
    "escalate_after_days",
    "escalate_every_hours",
    "quiet_after_save_minutes",
)


# The largest value of each setting: far beyond any use, and small enough for the date maths.
_MAX_VALUES = {
    "due_lead_days": 365,
    "undated_every_days": 365,
    "ask_after_days": 365,
    "ask_again_days": 365,
    "escalate_after_days": 365,
    "escalate_every_hours": 168,
    "snooze_short_minutes": 10080,
    "snooze_limit": 100,
    "quiet_after_save_minutes": 10080,
}


def _declare_count(key: str, default: int) -> None:
    def is_in_range(value: object) -> bool:
        return 0 < value <= _MAX_VALUES[key]

    settings.registry.declare(settings.Setting(key, "int", default, "follow_up", is_in_range))


for _key in _PACING_KEYS:
    _declare_count(_key, getattr(_DEFAULTS, _key))
for _key, _default in (("snooze_short_minutes", 60), ("snooze_limit", 3)):
    _declare_count(_key, _default)
settings.registry.declare(settings.Setting("morning_check", "bool", True, "follow_up"))


def _reschedule(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime) -> None:
    with changing_schedule(conn, user_id, at):
        pass  # the setting is written already


# Every setting that the next reminder, or what goes with it, is read from.
_FOLLOW_UP_KEYS = tuple(setting.key for setting in settings.registry.settings() if setting.module == "follow_up")
for _key in ("lunch_is_personal", "urgent_at_lunch", *_FOLLOW_UP_KEYS):
    settings.registry.on_change(_key, _reschedule)


@functools.cache
def _holidays() -> Mapping[date, str]:
    """The holiday file, read once. Tests replace this function."""
    return holidays.load()


def holidays_listed() -> Mapping[date, str]:
    """The holidays of the file, for whoever shows them."""
    return _holidays()


def calendar_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime) -> schedule.Calendar:
    """The user's calendar, with the holidays listed."""
    return load_calendar_in(conn, user_id, at, _holidays())


def create_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, item_id: uuid.UUID) -> None:
    """The follow-up row of a new item, with every default."""
    require_user(conn, user_id)
    conn.execute(
        "INSERT INTO follow_up (id, user_id, item_id, created_at) VALUES (%s, %s, %s, %s)",
        [uuid.uuid4(), user_id, item_id, at],
    )


def lock_waits(conn: psycopg.Connection, user_id: uuid.UUID) -> None:
    """Who waits for whom changes one at a time. Take it before any item lock; held to the end of the transaction."""
    require_user(conn, user_id)
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"wait:{user_id}"])


def waiting_on(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> list[uuid.UUID]:
    """The items that wait for this one. The caller holds `lock_waits`, which freezes the set."""
    require_user(conn, user_id)
    query = "SELECT item_id FROM follow_up WHERE user_id = %s AND waits_for_item_id = %s"
    return [row for (row,) in conn.execute(query, [user_id, item_id]).fetchall()]


def schedule_lock(conn: psycopg.Connection, user_id: uuid.UUID) -> None:
    """Changes of one user's schedule take turns: held to the end of the transaction."""
    require_user(conn, user_id)
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"schedule:{user_id}"])


@contextmanager
def changing_schedule(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime) -> Iterator[None]:
    """Every change to the week, a day off, a trip, the zone or a setting goes through here, in a savepoint
    of its own. It moves the next reminder of every open item.
    """
    require_aware(at)
    require_user(conn, user_id)
    with conn.transaction():
        schedule_lock(conn, user_id)
        yield
        recompute_in(conn, user_id, at)


def recompute_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_ids: Collection[uuid.UUID] | None = None,
) -> None:
    """Write when the items remind next, and those that wait for them. None means every open item."""
    require_aware(at)
    require_user(conn, user_id)
    _write(conn, user_id, at, lock_rows(conn, user_id, item_ids))


def respond_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, item_ids: Collection[uuid.UUID]) -> None:
    """The user answered about these items: note it and recompute them."""
    require_aware(at)
    require_user(conn, user_id)
    locked = lock_rows(conn, user_id, item_ids)
    conn.execute(
        "UPDATE follow_up SET last_response_at = %s WHERE user_id = %s AND item_id = ANY(%s)",
        [at, user_id, list(item_ids)],
    )
    _write(conn, user_id, at, locked)
    _silence(conn, user_id, at, item_ids)


def complete_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, item_id: uuid.UUID) -> None:
    """The item was done: a response that also starts the snooze count over."""
    # Before the response is noted: the one before it tells whether a pending question was answered already.
    lock_rows(conn, user_id, [item_id])
    since = _standing_since(conn, user_id, item_id)
    if since:
        _remind_instead(conn, user_id, item_id, since)
    respond_in(conn, user_id, at, [item_id])
    conn.execute("UPDATE follow_up SET snooze_count = 0 WHERE user_id = %s AND item_id = %s", [user_id, item_id])
    # A repeating item stays open, so `respond_in` alone leaves its messages.
    outbox_store.void_pending(conn, user_id, [item_id], since)
    # A bill's message lists the dates it owes, which a payment changes also when its line stays live.
    money = conn.execute("SELECT 1 FROM money WHERE user_id = %s AND item_id = %s", [user_id, item_id]).fetchone()
    outbox_store.mark_stale(conn, user_id, [item_id], at, None if money else since)


def _remind_instead(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, since: datetime) -> None:
    """A question not sent yet, about the occurrence after the one done, goes as a reminder (spec-delivery.md
    section 3). Sent as a question it would count as answered; its attempt changes too, or the item would wait
    for a reply. One that «Mantener» or an edit answered before this done stays a question, and is voided.
    """
    conn.execute(
        "WITH turned AS (UPDATE outbox SET kind = 'reminder' WHERE user_id = %(user)s AND id IN ("
        "SELECT o.id FROM outbox AS o JOIN follow_up AS f ON f.user_id = o.user_id AND f.item_id = o.item_id"
        " WHERE o.user_id = %(user)s AND o.item_id = %(item)s AND o.status = 'pending' AND o.kind = 'ask'"
        " AND o.scheduled_for >= %(since)s"
        " AND (f.last_response_at IS NULL OR o.scheduled_for >= f.last_response_at)"
        " ORDER BY o.id FOR UPDATE OF o) RETURNING attempt_id)"
        " UPDATE follow_up_attempt SET kind = 'reminder' WHERE user_id = %(user)s"
        " AND id IN (SELECT attempt_id FROM turned)",
        {"user": user_id, "item": item_id, "since": since},
    )


def _standing_since(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> datetime | None:
    """When the first day of the occurrence that an open repeating item stands on began, on the user's calendar.

    A done does not void the messages scheduled from then on: they are about that occurrence, not the one closed.
    None for any other item.
    """
    query = (
        "SELECT d.first_day, d.last_day, d.at FROM item_date AS d"
        " JOIN item AS i ON i.user_id = d.user_id AND i.id = d.item_id"
        " JOIN follow_up AS f ON f.user_id = d.user_id AND f.item_id = d.item_id"
        " WHERE d.user_id = %s AND d.item_id = %s AND i.state = 'open' AND f.repeat_every IS NOT NULL"
    )
    dates = conn.execute(query, [user_id, item_id]).fetchall()
    if not dates:
        return None
    zone = zone_of(conn, user_id)
    return datetime.combine(min(pacing.day_of(pacing.Dated(*date_), zone) for date_ in dates), time(0), zone)


def release_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, item_id: uuid.UUID) -> tuple[uuid.UUID, ...]:
    """The item was dropped: end the waits on it and return the items that waited. The caller holds `lock_waits`,
    and marks the sent messages of them all.
    """
    require_aware(at)
    require_user(conn, user_id)
    locked = lock_rows(conn, user_id, [item_id])
    released = conn.execute(
        "UPDATE follow_up SET waits_for_item_id = NULL, waits_since = NULL"
        " WHERE user_id = %s AND waits_for_item_id = %s RETURNING item_id",
        [user_id, item_id],
    ).fetchall()
    conn.execute(
        "UPDATE follow_up SET last_response_at = %s WHERE user_id = %s AND item_id = %s", [at, user_id, item_id]
    )
    _write(conn, user_id, at, locked)
    outbox_store.void_pending(conn, user_id, [item_id])
    return tuple(sorted(row[0] for row in released))


def silence_messages(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, item_ids: Collection[uuid.UUID]
) -> None:
    """Void what is not sent yet and mark what was, for editing. The `follow_up` rows are locked first."""
    outbox_store.void_pending(conn, user_id, item_ids)
    outbox_store.mark_stale(conn, user_id, item_ids, at)


def _silence(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, item_ids: Collection[uuid.UUID]) -> None:
    """`silence_messages` for those of the items that are closed or snoozed."""
    rows = conn.execute(
        "SELECT i.id FROM item AS i LEFT JOIN follow_up AS f ON f.user_id = i.user_id AND f.item_id = i.id"
        " WHERE i.user_id = %s AND i.id = ANY(%s) AND (i.state <> 'open' OR f.paused_until > %s)",
        [user_id, list(item_ids), at],
    ).fetchall()
    silence_messages(conn, user_id, at, [row for (row,) in rows])


def lock_rows(conn: psycopg.Connection, user_id: uuid.UUID, item_ids: Collection[uuid.UUID] | None) -> list[uuid.UUID]:
    """Lock, in one query and in item order, every row about to be written. Returns their item ids."""
    if item_ids is None:
        rows = conn.execute(
            "SELECT f.item_id FROM follow_up AS f JOIN item AS i ON i.user_id = f.user_id AND i.id = f.item_id"
            " WHERE f.user_id = %s AND i.state = 'open' ORDER BY f.item_id FOR UPDATE OF f",
            [user_id],
        )
    else:
        ids = list(item_ids)
        rows = conn.execute(
            "SELECT item_id FROM follow_up WHERE user_id = %s"
            " AND (item_id = ANY(%s) OR waits_for_item_id = ANY(%s)) ORDER BY item_id FOR UPDATE",
            [user_id, ids, ids],
        )
    return [row[0] for row in rows]


def _write(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, item_ids: list[uuid.UUID]) -> None:
    if not item_ids:
        return
    calendar = calendar_in(conn, user_id, at)
    rules = rules_in(conn, user_id)
    for item_id in item_ids:
        facts = facts_in(conn, user_id, item_id)
        fire = pacing.next_fire(facts, calendar, rules, at)
        if not fire and not pacing.is_silent(facts):
            log.warning("no instant is allowed, user_id=%s item_id=%s", user_id, item_id)
        next_at = fire.at if fire else None
        if fire and _was_attempted(conn, user_id, item_id, fire.at):
            next_at = pacing.next_after(facts, calendar, rules, at, fire.at, fire.kind)
        set_next_fire(conn, user_id, item_id, next_at)


def set_next_fire(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime | None) -> None:
    """The one column `ticker` may write. The caller holds the row's lock."""
    conn.execute("UPDATE follow_up SET next_fire_at = %s WHERE user_id = %s AND item_id = %s", [at, user_id, item_id])


def rules_in(conn: psycopg.Connection, user_id: uuid.UUID) -> pacing.Settings:
    """The user's settings of the pacing rules."""
    return pacing.Settings(**{key: settings.registry.value(conn, user_id, key) for key in _PACING_KEYS})


def _was_attempted(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, scheduled_for: datetime) -> bool:
    query = (
        "SELECT 1 FROM follow_up_attempt AS a JOIN follow_up AS f ON f.user_id = a.user_id AND f.id = a.follow_up_id"
        " WHERE f.user_id = %s AND f.item_id = %s AND a.scheduled_for = %s"
    )
    return conn.execute(query, [user_id, item_id, scheduled_for]).fetchone() is not None


def facts_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> pacing.Facts:
    """What the pacing rules need of one item that has a follow-up row."""
    require_user(conn, user_id)
    row = (
        conn.cursor(row_factory=namedtuple_row)
        .execute(
            "SELECT f.*, i.state, i.urgent, m.direction AS money, w.state AS awaited_state FROM follow_up AS f"
            " JOIN item AS i ON i.user_id = f.user_id AND i.id = f.item_id"
            " LEFT JOIN money AS m ON m.user_id = f.user_id AND m.item_id = f.item_id"
            " LEFT JOIN item AS w ON w.user_id = f.user_id AND w.id = f.waits_for_item_id"
            " WHERE f.user_id = %s AND f.item_id = %s",
            [user_id, item_id],
        )
        .fetchone()
    )
    dates = conn.execute(
        "SELECT role, first_day, last_day, at FROM item_date WHERE user_id = %s AND item_id = %s",
        [user_id, item_id],
    )
    repeat = repeat_of(conn, user_id, item_id)
    closed = closed_of(conn, user_id, item_id) if repeat else frozenset()
    awaited = row.waits_for_item_id
    return pacing.Facts(
        created_at=row.created_at,
        state=row.state,
        urgent=row.urgent,
        dates={role: pacing.Dated(*columns) for role, *columns in dates},
        money=row.money,
        pace_every=row.pace_every,
        pace_unit=row.pace_unit,
        on_ignore=row.on_ignore,
        paused_until=row.paused_until,
        paused_exact=row.paused_exact,
        last_response_at=row.last_response_at,
        repeat=repeat,
        turn_days=row.turn_days,
        turn_anchor=row.turn_anchor,
        waits_since=row.waits_since,
        awaited_closed=row.awaited_state == "done",
        awaited_done_at=_done_at(conn, user_id, awaited) if awaited else None,
        done_at=_done_at(conn, user_id, item_id),
        rules=item_rules_in(conn, user_id, item_id),
        attempts=_attempts(conn, user_id, row.id, row.last_response_at),
        closed=closed,
    )


def repeat_of(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> Repeat | None:
    row = conn.execute(
        "SELECT repeat_every, repeat_unit, repeat_up_to, repeat_from, repeat_anchor FROM follow_up"
        " WHERE user_id = %s AND item_id = %s",
        [user_id, item_id],
    ).fetchone()
    return Repeat(*row) if row and row[0] else None


def closed_of(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> frozenset[date]:
    """The occurrences that have a completion that was not undone."""
    rows = conn.execute(
        "SELECT occurrence_on FROM completion"
        " WHERE user_id = %s AND item_id = %s AND undone_at IS NULL AND occurrence_on IS NOT NULL",
        [user_id, item_id],
    )
    return frozenset(day for (day,) in rows)


def yesterday_open_in(conn: psycopg.Connection, user_id: uuid.UUID, day: date, zone: ZoneInfo) -> tuple[uuid.UUID, ...]:
    """The open items reminded or asked about on `day`, with no completion dated that day.

    A message answered since by done or skip is left out: a repeating item stays open, on its next occurrence.
    """
    require_user(conn, user_id)
    starts = datetime.combine(day, time(0), zone)
    rows = conn.execute(
        "SELECT o.item_id, o.scheduled_for, o.delivered_at FROM outbox AS o"
        " JOIN item AS i ON i.user_id = o.user_id AND i.id = o.item_id"
        " WHERE o.user_id = %(user)s AND o.kind IN ('reminder', 'ask')"
        " AND o.delivered_at >= %(starts)s AND o.delivered_at < %(ends)s AND i.state = 'open'"
        " AND NOT EXISTS (SELECT 1 FROM follow_up AS f WHERE f.user_id = o.user_id AND f.item_id = o.item_id"
        " AND f.skipped_at >= o.delivered_at)"
        " ORDER BY o.item_id",
        {"user": user_id, "starts": starts, "ends": starts + timedelta(days=1)},
    ).fetchall()
    still_open = dict.fromkeys(
        item_id
        for item_id, about, delivered_at in rows
        if not closing_in(conn, user_id, item_id, about, delivered_at, day)
        and not money_answered(conn, user_id, item_id, delivered_at, day)
    )
    return tuple(still_open)


def money_answered(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, since: datetime, day: date | None = None
) -> bool:
    """A payment closes the oldest date owed, which can be long past: on an item with money, any one since counts."""
    query = (
        "SELECT 1 FROM completion AS c WHERE c.user_id = %s AND c.item_id = %s AND c.undone_at IS NULL"
        " AND (c.recorded_at >= %s OR c.done_on = %s)"
        " AND EXISTS (SELECT 1 FROM money AS m WHERE m.user_id = c.user_id AND m.item_id = c.item_id)"
    )
    return conn.execute(query, [user_id, item_id, since, day]).fetchone() is not None


def closing_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    about: datetime,
    since: datetime,
    done_on: date | None = None,
) -> list[uuid.UUID]:
    """The completions recorded since `since`, or dated `done_on`, that closed what a message scheduled at `about`
    was about. Oldest first. It reads only columns that `ticker` may read.

    A done of an occurrence says nothing about a message scheduled from the day the next one began.
    """
    completions = conn.execute(
        "SELECT id, occurrence_on, done_on FROM completion WHERE user_id = %s AND item_id = %s"
        " AND undone_at IS NULL AND (recorded_at >= %s OR done_on = %s) ORDER BY recorded_at, id",
        [user_id, item_id, since, done_on],
    ).fetchall()
    if not completions:
        return []
    repeat = repeat_of(conn, user_id, item_id)
    day = about.astimezone(zone_of(conn, user_id)).date()
    # The dates already closed are jumped over, as the move after a done does.
    closed = closed_of(conn, user_id, item_id)
    return [
        completion_id
        for completion_id, closed_on, on in completions
        if not repeat or not closed_on or repeat.next_date(closed_on, on, closed) > day
    ]


def clear_pause(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> None:
    """End a snooze. The caller holds the row's lock."""
    conn.execute(
        "UPDATE follow_up SET paused_until = NULL, paused_exact = false WHERE user_id = %s AND item_id = %s",
        [user_id, item_id],
    )


def _done_at(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> datetime | None:
    """When the latest completion that was not undone was recorded."""
    query = "SELECT max(recorded_at) FROM completion WHERE user_id = %s AND item_id = %s AND undone_at IS NULL"
    return conn.execute(query, [user_id, item_id]).fetchone()[0]


def _attempts(
    conn: psycopg.Connection, user_id: uuid.UUID, follow_up_id: uuid.UUID, since: datetime | None
) -> tuple[pacing.Attempt, ...]:
    """The attempts the rules look at: those since the last response, and the latest of each kind."""
    rows = conn.execute(
        "SELECT a.scheduled_for, a.fired_at, a.kind, o.delivered_at FROM follow_up_attempt AS a"
        " LEFT JOIN outbox AS o ON o.user_id = a.user_id AND o.attempt_id = a.id"
        " WHERE a.user_id = %(user)s AND a.follow_up_id = %(follow_up)s"
        " AND (%(since)s::timestamptz IS NULL OR a.fired_at >= %(since)s OR o.delivered_at > %(since)s"
        " OR a.fired_at = (SELECT max(l.fired_at) FROM follow_up_attempt AS l"
        " WHERE l.user_id = a.user_id AND l.follow_up_id = a.follow_up_id AND l.kind = a.kind))"
        " ORDER BY a.fired_at",
        {"user": user_id, "follow_up": follow_up_id, "since": since},
    )
    return tuple(pacing.Attempt(*row) for row in rows)
