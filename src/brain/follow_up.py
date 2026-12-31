"""How an open item is followed up: pace, repeat, turn, wait and the next reminder (spec-follow-up.md).

Every operation is a pair: `name` opens the user's transaction and `name_in` works inside one.
"""

import uuid
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import psycopg

from brain import follow_up_store, items, ledger, occurrences, outbox_store, pacing, settings, states
from brain.calendar_store import item_rules_in, zone_of
from brain.clock import require_aware
from brain.db.session import as_user, require_user
from brain.errors import NotFound
from brain.repeats import Repeat

PACE_UNITS = ("hour", "day")
REPEAT_UNITS = ("day", "week", "month", "year")
REPEAT_FROM = ("date", "done")
ON_IGNORE = ("ask", "never", "escalate")
# The longest pace, repeat or turn: far beyond any use, and small enough for the date maths.
MAX_EVERY = 1000
# «1 hora», «Más tarde», «Mañana» and «Otra fecha».
SNOOZE_CHOICES = ("hour", "later", "tomorrow", "date")


@dataclass(frozen=True)
class Snoozed:
    """What a snooze replaced, for its undo button."""

    previous_paused_until: datetime | None
    previous_count: int
    revision: int
    ask: bool  # keep, another date or drop must be asked now
    previous_paused_exact: bool = False


def yesterday_open(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime) -> tuple[uuid.UUID, ...]:
    """What the morning check lists. `at` is the check's `scheduled_for`, so a late send lists the same day.

    A tick on one of them is `done` with `done_on` the day before `at`.
    """
    with as_user(conn, user_id):
        return yesterday_open_in(conn, user_id, at)


def yesterday_open_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime) -> tuple[uuid.UUID, ...]:
    require_aware(at)
    require_user(conn, user_id)
    zone = zone_of(conn, user_id)
    yesterday = at.astimezone(zone).date() - timedelta(days=1)
    return follow_up_store.yesterday_open_in(conn, user_id, yesterday, zone)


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


def set_repeat(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    every: int | None,
    unit: str | None,
    repeat_from: str = "date",
    up_to: int | None = None,
) -> None:
    """Make the item come back every so many days, weeks, months or years, counted from its date (`date`) or from
    the day it is done (`done`). `up_to` is the second number of «cada 2 o 3 días». None ends the repeat.
    """
    with as_user(conn, user_id):
        set_repeat_in(conn, user_id, item_id, at, every, unit, repeat_from, up_to)


def set_repeat_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    every: int | None,
    unit: str | None,
    repeat_from: str = "date",
    up_to: int | None = None,
) -> None:
    with _changing(conn, user_id, at, item_id):
        if every is None and unit is None:
            _save_repeat(conn, user_id, item_id, None)
            return
        _check_repeat(every, unit, repeat_from, up_to)
        _check_money(conn, user_id, item_id, repeat_from)
        current = follow_up_store.repeat_of(conn, user_id, item_id)
        # A repeated tap keeps the series: the date may have been moved within its occurrence.
        if current and (current.every, current.unit, current.repeat_from, current.up_to) == (
            every,
            unit,
            repeat_from,
            up_to,
        ):
            return
        today = at.astimezone(zone_of(conn, user_id)).date()
        anchor = _first_occurrence(conn, user_id, item_id, today, every, unit, up_to)
        _save_repeat(conn, user_id, item_id, Repeat(every, unit, up_to, repeat_from, anchor))


def skip_once(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, seen_day: date) -> bool:
    """Leave this occurrence out. Nothing if the date changed since `seen_day` was shown. Whether it changed."""
    with as_user(conn, user_id):
        return skip_once_in(conn, user_id, item_id, at, seen_day)


def skip_once_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, seen_day: date
) -> bool:
    require_aware(at)
    require_user(conn, user_id)
    states.lock_item(conn, user_id, item_id)
    occurrence = occurrences.occurrence_of(conn, user_id, item_id)
    query = "SELECT state FROM item WHERE user_id = %s AND id = %s"
    state = conn.execute(query, [user_id, item_id]).fetchone()[0]
    if not occurrence or occurrence.day != seen_day or state != "open":
        return False
    with _changing(conn, user_id, at, item_id):
        # Each unpaid month of a bill stays owed.
        if ledger.has_money_in(conn, user_id, item_id):
            raise ValueError("an occurrence with money is not skipped")
        follow_up_store.clear_pause(conn, user_id, item_id)
        _skip(conn, user_id, item_id, occurrence, at.astimezone(occurrence.zone).date())
        conn.execute("UPDATE follow_up SET skipped_at = %s WHERE user_id = %s AND item_id = %s", [at, user_id, item_id])
    follow_up_store.silence_messages(conn, user_id, at, [item_id])
    return True


def snooze_choices(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime) -> tuple[str, ...]:
    """The choices to show now: «Más tarde» only when free time still starts today."""
    with as_user(conn, user_id):
        return snooze_choices_in(conn, user_id, at)


def snooze_choices_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime) -> tuple[str, ...]:
    require_aware(at)
    require_user(conn, user_id)
    if _later_today(conn, user_id, at):
        return SNOOZE_CHOICES
    return tuple(choice for choice in SNOOZE_CHOICES if choice != "later")


def snooze(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    choice: str,
    seen_revision: int,
    day: date | None = None,
) -> Snoozed | None:
    """Hold the item's reminders back; no date moves. `day` goes with the choice `date`. None, with nothing
    written, if the item is not open or was snoozed or unsnoozed since `seen_revision` was shown.
    """
    with as_user(conn, user_id):
        return snooze_in(conn, user_id, item_id, at, choice, seen_revision, day)


def snooze_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    choice: str,
    seen_revision: int,
    day: date | None = None,
) -> Snoozed | None:
    require_aware(at)
    require_user(conn, user_id)
    states.lock_item(conn, user_id, item_id)
    query = (
        "SELECT f.paused_until, f.paused_exact, f.snooze_count, f.snooze_revision, f.on_ignore, i.state, i.urgent"
        " FROM follow_up AS f JOIN item AS i ON i.user_id = f.user_id AND i.id = f.item_id"
        " WHERE f.user_id = %s AND f.item_id = %s"
    )
    row = conn.execute(query, [user_id, item_id]).fetchone()
    if not row:
        return None
    previous, previous_exact, count, revision, on_ignore, state, urgent = row
    if state != "open" or revision != seen_revision:
        return None
    with _changing(conn, user_id, at, item_id):
        until = _snoozed_until(conn, user_id, item_id, at, choice, day, urgent)
        _save_snooze(conn, user_id, item_id, until, choice == "hour", count + 1, revision + 1)
    return Snoozed(previous, count, revision + 1, _asks(conn, user_id, on_ignore, count + 1), previous_exact)


def standing_snooze_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime
) -> Snoozed | None:
    """The snooze that holds an open item back at `at`, for a repeated request. It holds nothing to undo to."""
    require_aware(at)
    require_user(conn, user_id)
    query = (
        "SELECT f.snooze_count, f.snooze_revision, f.on_ignore FROM follow_up AS f"
        " JOIN item AS i ON i.user_id = f.user_id AND i.id = f.item_id"
        " WHERE f.user_id = %s AND f.item_id = %s AND i.state = 'open' AND f.paused_until > %s"
    )
    row = conn.execute(query, [user_id, item_id, at]).fetchone()
    if not row:
        return None
    count, revision, on_ignore = row
    return Snoozed(None, max(count - 1, 0), revision, _asks(conn, user_id, on_ignore, count))


def revision_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> int:
    """How often the item was snoozed or unsnoozed, for a button or a request to tell a later change."""
    require_user(conn, user_id)
    query = "SELECT snooze_revision FROM follow_up WHERE user_id = %s AND item_id = %s"
    row = conn.execute(query, [user_id, item_id]).fetchone()
    return row[0] if row else 0


def _asks(conn: psycopg.Connection, user_id: uuid.UUID, on_ignore: str | None, count: int) -> bool:
    return on_ignore != "never" and count >= settings.registry.value(conn, user_id, "snooze_limit")


def undo_snooze(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, snoozed: Snoozed
) -> bool | None:
    """Put back the pause and the count. None, with nothing written, if a later snooze or undo came first."""
    with as_user(conn, user_id):
        return undo_snooze_in(conn, user_id, item_id, at, snoozed)


def undo_snooze_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, snoozed: Snoozed
) -> bool | None:
    require_aware(at)
    require_user(conn, user_id)
    states.lock_item(conn, user_id, item_id)
    query = "SELECT snooze_revision FROM follow_up WHERE user_id = %s AND item_id = %s"
    row = conn.execute(query, [user_id, item_id]).fetchone()
    if not row or row[0] != snoozed.revision:
        return None
    with _changing(conn, user_id, at, item_id):
        _save_snooze(
            conn,
            user_id,
            item_id,
            snoozed.previous_paused_until,
            snoozed.previous_paused_exact,
            snoozed.previous_count,
            snoozed.revision + 1,
        )
    outbox_store.mark_stale(conn, user_id, [item_id], at)
    return True


def keep(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime) -> None:
    """«Mantener»: the item returns to its pace, and the count of snoozes starts over."""
    with as_user(conn, user_id):
        keep_in(conn, user_id, item_id, at)


def keep_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime) -> None:
    with _changing(conn, user_id, at, item_id):
        conn.execute("UPDATE follow_up SET snooze_count = 0 WHERE user_id = %s AND item_id = %s", [user_id, item_id])
        snoozed = _is_snoozed(conn, user_id, item_id, at)
        follow_up_store.clear_pause(conn, user_id, item_id)
    if snoozed:
        outbox_store.mark_stale(conn, user_id, [item_id], at)


def _is_snoozed(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime) -> bool:
    query = "SELECT 1 FROM follow_up WHERE user_id = %s AND item_id = %s AND paused_until > %s"
    return conn.execute(query, [user_id, item_id, at]).fetchone() is not None


def reschedule(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, day: date
) -> date | None:
    """Move the item, or this occurrence of a repeating one, to another day; the series stays.

    Returns the day it had, or None if it had no date and got an `on`.
    """
    with as_user(conn, user_id):
        return reschedule_in(conn, user_id, item_id, at, day)


def reschedule_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, day: date
) -> date | None:
    with _changing(conn, user_id, at, item_id):
        # An exact type: datetime is a subclass of date.
        if type(day) is not date:
            raise ValueError("not a day")
        snoozed = _is_snoozed(conn, user_id, item_id, at)
        follow_up_store.clear_pause(conn, user_id, item_id)
        occurrence = occurrences.occurrence_of(conn, user_id, item_id)
        if not occurrence:
            previous = _move_one_off(conn, user_id, item_id, day)
        else:
            repeat = occurrence.repeat
            if repeat.repeat_from == "date":
                current = _current_slot(conn, user_id, item_id, occurrence, at.astimezone(occurrence.zone).date())
                if not current <= day < repeat.after(current):
                    raise ValueError("another date stays before the next occurrence")
            occurrences.move_all(conn, user_id, item_id, occurrence, day)
            previous = occurrence.day
    if snoozed:
        outbox_store.mark_stale(conn, user_id, [item_id], at)
    return previous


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
    # shortcut: a tap redelivered once the awaited item is done waits again; the data cannot tell it from a new one
    standing = awaited_id is not None and rhythm_in(conn, user_id, item_id).awaited_id == awaited_id
    with _changing(conn, user_id, at, item_id):
        if awaited_id is not None:
            _check_awaited(conn, user_id, item_id, awaited_id)
        conn.execute(
            # A repeated tap keeps the first instant: a completion since then still counts. An ended wait starts anew.
            "UPDATE follow_up SET waits_since = CASE WHEN %(standing)s THEN waits_since ELSE %(since)s END,"
            " waits_for_item_id = %(awaited)s WHERE user_id = %(user)s AND item_id = %(item)s",
            {
                "standing": standing,
                "awaited": awaited_id,
                "since": None if awaited_id is None else at,
                "user": user_id,
                "item": item_id,
            },
        )


def next_reminder(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, *, see_private: bool = True
) -> datetime | None:
    """When the item reminds next, or None if nothing is to be sent."""
    with as_user(conn, user_id):
        return next_reminder_in(conn, user_id, item_id, see_private=see_private)


def next_reminder_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, *, see_private: bool = True
) -> datetime | None:
    require_user(conn, user_id)
    states.require_visible_in(conn, user_id, item_id, see_private)
    row = conn.execute(
        "SELECT f.next_fire_at FROM item AS i LEFT JOIN follow_up AS f ON f.user_id = i.user_id AND f.item_id = i.id"
        " WHERE i.user_id = %s AND i.id = %s",
        [user_id, item_id],
    ).fetchone()
    if row is None:
        raise NotFound
    return row[0]


@dataclass(frozen=True)
class Rhythm:
    """How an item comes back. Each of the first three is None if the item has none."""

    pace: tuple[int, str] | None  # every, unit
    repeat: tuple[int, str, int | None, str] | None  # every, unit, up_to, repeat_from
    turns: tuple[int, date] | None  # days, anchor
    on_ignore: str
    awaited_id: uuid.UUID | None  # the item it still waits for


def rhythm(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, *, see_private: bool = True) -> Rhythm:
    with as_user(conn, user_id):
        return rhythm_in(conn, user_id, item_id, see_private=see_private)


def rhythm_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, *, see_private: bool = True) -> Rhythm:
    """Without `see_private`, a private item is `NotFound` and a wait for one is not told."""
    require_user(conn, user_id)
    states.require_visible_in(conn, user_id, item_id, see_private)
    row = conn.execute(
        "SELECT f.pace_every, f.pace_unit, f.repeat_every, f.repeat_unit, f.repeat_up_to, f.repeat_from,"
        " f.turn_days, f.turn_anchor, f.on_ignore,"
        # A wait ends once the awaited item is done for good, or done after it began and after this one was last done.
        " CASE WHEN NOT EXISTS (SELECT FROM item AS d WHERE d.user_id = i.user_id"
        " AND d.id = f.waits_for_item_id AND d.state = 'done')"
        " AND NOT EXISTS (SELECT FROM completion AS c WHERE c.user_id = i.user_id"
        " AND c.item_id = f.waits_for_item_id AND c.undone_at IS NULL AND c.recorded_at > greatest(f.waits_since,"
        " (SELECT max(o.recorded_at) FROM completion AS o WHERE o.user_id = i.user_id AND o.item_id = i.id"
        " AND o.undone_at IS NULL)))"
        " AND (%s OR NOT EXISTS (SELECT FROM item AS w WHERE w.user_id = i.user_id"
        " AND w.id = f.waits_for_item_id AND w.is_private))"
        " THEN f.waits_for_item_id END FROM item AS i"
        " LEFT JOIN follow_up AS f ON f.user_id = i.user_id AND f.item_id = i.id"
        " WHERE i.user_id = %s AND i.id = %s",
        [see_private, user_id, item_id],
    ).fetchone()
    if row is None:
        raise NotFound
    every, unit, *repeat, turn_days, anchor, on_ignore, awaited_id = row
    pace = (every, unit) if every else None
    turns = (turn_days, anchor) if turn_days else None
    return Rhythm(pace, tuple(repeat) if repeat[0] else None, turns, on_ignore or "ask", awaited_id)


def owed(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, *, see_private: bool = True
) -> list[date]:
    """The unpaid dates of a repeating bill up to today, the oldest first."""
    with as_user(conn, user_id):
        return owed_in(conn, user_id, item_id, at, see_private=see_private)


def owed_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, *, see_private: bool = True
) -> list[date]:
    require_aware(at)
    require_user(conn, user_id)
    states.lock_item(conn, user_id, item_id)
    states.require_visible_in(conn, user_id, item_id, see_private)
    occurrence = occurrences.occurrence_of(conn, user_id, item_id)
    if not occurrence or not ledger.has_money_in(conn, user_id, item_id):
        raise ValueError("not a repeating bill")
    today = at.astimezone(occurrence.zone).date()
    return occurrence.repeat.owed(occurrence.day, today, follow_up_store.closed_of(conn, user_id, item_id))


def recompute(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, item_ids: Collection[uuid.UUID] | None = None
) -> None:
    """Write again when the items remind next. None means every open item."""
    with as_user(conn, user_id):
        follow_up_store.recompute_in(conn, user_id, at, item_ids)


def _move_one_off(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, day: date) -> date | None:
    """Move its `due`, else its `on`, else its `start`; the other dates stay."""
    dates = occurrences.dates_of(conn, user_id, item_id)
    role = next((role for role in occurrences.ROLES if role in dates), None)
    if not role:
        occurrences.save_date(conn, user_id, item_id, "on", pacing.Dated(day, day))
        return None
    zone = zone_of(conn, user_id)
    old = pacing.day_of(dates[role], zone)
    occurrences.save_date(conn, user_id, item_id, role, occurrences.shifted(dates[role], day - old, zone))
    return old


def _current_slot(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    occurrence: occurrences.Occurrence,
    today: date,
) -> date:
    """The series date a `date` repeat is at: the latest that arrived, also when the item still stands on an
    earlier one. A bill stays on its own, as each unpaid date is owed.
    """
    if ledger.has_money_in(conn, user_id, item_id):
        return occurrence.slot
    return max(occurrence.slot, occurrence.repeat.slot(today) or occurrence.slot)


def _later_today(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime) -> datetime | None:
    """The start of the next free time, if it is today."""
    calendar = follow_up_store.calendar_in(conn, user_id, at)
    free = calendar.next_free(at)
    if free and free.astimezone(calendar.zone).date() == at.astimezone(calendar.zone).date():
        return free
    return None


def date_snooze_until(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, day: date
) -> datetime:
    """The instant a snooze to `day` holds the item until."""
    query = "SELECT urgent FROM item WHERE user_id = %s AND id = %s"
    (urgent,) = conn.execute(query, [user_id, item_id]).fetchone()
    return _snoozed_until(conn, user_id, item_id, at, "date", day, urgent)


def _snoozed_until(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    choice: str,
    day: date | None,
    urgent: bool,
) -> datetime:
    if choice not in SNOOZE_CHOICES:
        raise ValueError("unknown kind of snooze")
    if (day is not None) != (choice == "date"):
        raise ValueError("a day goes with the choice of another date only")
    if choice == "hour":
        return at + timedelta(minutes=settings.registry.value(conn, user_id, "snooze_short_minutes"))
    if choice == "later":
        free = _later_today(conn, user_id, at)
        if not free:
            raise ValueError("there is no free time later today")
        return free
    calendar = follow_up_store.calendar_in(conn, user_id, at)
    today = at.astimezone(calendar.zone).date()
    if choice == "tomorrow":
        day = today + timedelta(days=1)
    # An exact type: datetime is a subclass of date.
    elif type(day) is not date or day <= today:
        raise ValueError("another date is a day after today")
    midnight = datetime.combine(day, time(0), calendar.zone)
    until = calendar.next_allowed(item_rules_in(conn, user_id, item_id), midnight, urgent)
    if not until:
        raise ValueError("no instant is allowed from that day")
    return until


def _save_snooze(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    paused_until: datetime | None,
    paused_exact: bool,
    count: int,
    revision: int,
) -> None:
    conn.execute(
        "UPDATE follow_up SET paused_until = %s, paused_exact = %s, snooze_count = %s, snooze_revision = %s"
        " WHERE user_id = %s AND item_id = %s",
        [paused_until, paused_exact, count, revision, user_id, item_id],
    )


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


def _check_repeat(every: int | None, unit: str | None, repeat_from: str, up_to: int | None) -> None:
    _check_length(every)
    if unit not in REPEAT_UNITS or repeat_from not in REPEAT_FROM:
        raise ValueError("unknown kind of repeat")
    if up_to is not None:
        _check_length(up_to)
        if repeat_from != "done" or up_to <= every:
            raise ValueError("a second number follows a `done` repeat, and is the larger one")


def _check_money(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, repeat_from: str) -> None:
    """The item's lock guards this: every write of money takes it, and `app` cannot lock `money`."""
    query = "SELECT direction, outstanding FROM item_balance WHERE user_id = %s AND item_id = %s"
    money = conn.execute(query, [user_id, item_id]).fetchone()
    if not money:
        return
    direction, outstanding = money
    query = (
        "SELECT 1 FROM ledger_entry AS e WHERE e.user_id = %s AND e.item_id = %s AND e.entry_type = 'principal'"
        " AND NOT EXISTS (SELECT FROM ledger_entry AS r WHERE r.user_id = e.user_id AND r.reverses_entry_id = e.id)"
    )
    if outstanding > 0 or conn.execute(query, [user_id, item_id]).fetchone():
        raise ValueError("an item with a balance cannot repeat")
    if direction in ("held", "advance") or repeat_from == "done":
        raise ValueError("a repeating item cannot take this money")


def _first_occurrence(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    today: date,
    every: int,
    unit: str,
    up_to: int | None,
) -> date:
    """Give the item the dates a repeat needs, and return the day of the one that repeats."""
    dates = occurrences.dates_of(conn, user_id, item_id)
    zone = zone_of(conn, user_id)
    role = next((role for role in occurrences.ROLES if role in dates), None)
    if up_to is None:
        if role:
            return pacing.day_of(dates[role], zone)
        occurrences.save_date(conn, user_id, item_id, "on", pacing.Dated(today, today))
        return today
    # «2 o 3 días»: a `start` and a `due`, and no `on`.
    day = pacing.day_of(dates[role], zone) if role else today
    gap = occurrences.slack(Repeat(every, unit, up_to, "done", day))
    start, due = (day - gap, day) if role == "due" else (day, day + gap)
    # Both ends come from the date the item had.
    ends = {"start": dates[role], "due": dates[role]} if role else {}
    occurrences.save_date(conn, user_id, item_id, "on", None)
    occurrences.move_slack(conn, user_id, item_id, ends, zone, start, due)
    return due


def _save_repeat(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, repeat: Repeat | None) -> None:
    values = [None] * 5
    if repeat:
        values = [repeat.every, repeat.unit, repeat.up_to, repeat.repeat_from, repeat.anchor]
    conn.execute(
        "UPDATE follow_up SET repeat_every = %s, repeat_unit = %s, repeat_up_to = %s, repeat_from = %s,"
        " repeat_anchor = %s WHERE user_id = %s AND item_id = %s",
        [*values, user_id, item_id],
    )


def _skip(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    occurrence: occurrences.Occurrence,
    today: date,
) -> None:
    repeat = occurrence.repeat
    if repeat.repeat_from == "date":
        closed = follow_up_store.closed_of(conn, user_id, item_id)
        current = _current_slot(conn, user_id, item_id, occurrence, today)
        following = repeat.next_date(current, today, closed)
        occurrences.move_all(conn, user_id, item_id, occurrence, following)
        return
    # A `done` repeat has no series: it counts from today, or from a date still to come.
    first = occurrence.day if repeat.up_to is None else occurrence.day - occurrences.slack(repeat)
    base = max(today, first)
    following = repeat.next_date(first, base)
    if repeat.up_to is None:
        occurrences.move_all(conn, user_id, item_id, occurrence, following)
    else:
        occurrences.move_slack(
            conn, user_id, item_id, occurrence.dates, occurrence.zone, following, repeat.due_after(base)
        )
