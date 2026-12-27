"""Done, drop and undo (spec-items.md section 4). The database functions make the change.

Every operation is a pair: `name` opens the user's transaction and `name_in` works inside one.
"""

import uuid
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

import psycopg

from brain import follow_up_store, occurrences, outbox_store
from brain.clock import require_aware
from brain.db.session import as_user, require_user
from brain.errors import HeldOpen, NotFound, NotOpen, refusals
from brain.lists import MAX_NAME, check_text, clean_optional


@dataclass(frozen=True)
class Done:
    completion_id: uuid.UUID
    new: bool  # False when the same request had already been made


@dataclass(frozen=True)
class Dropped:
    released: tuple[uuid.UUID, ...]  # the items that waited for the dropped one


def done(conn, user_id, item_id, request_key, at, done_on=None):
    with as_user(conn, user_id):
        return done_in(conn, user_id, item_id, request_key, at, done_on)


def done_in(conn, user_id, item_id, request_key, at, done_on=None):
    """None if the item is not open. `done_on` is the user's day of `at`, or an earlier one."""
    if not request_key:
        raise ValueError("the request key is empty")
    check_text(request_key, MAX_NAME)
    # Such a key ties a completion to the entry that caused it; the database refuses it less readably.
    if request_key.startswith("ledger:"):
        raise ValueError("the request key starts with a reserved prefix")
    require_aware(at)
    require_user(conn, user_id)
    lock_item(conn, user_id, item_id)
    zone = conn.execute("SELECT timezone FROM app_user WHERE id = %s", [user_id]).fetchone()[0]
    today = at.astimezone(ZoneInfo(zone)).date()
    if done_on is None:
        done_on = today
    # An exact type: datetime is a subclass of date.
    if type(done_on) is not date or done_on > today:
        raise ValueError("the day it was done is a day, not after today")
    occurrence = occurrences.occurrence_of(conn, user_id, item_id)
    closing = None if occurrence is None else closing_of(conn, user_id, item_id, occurrence, done_on, today)
    new_id = uuid.uuid4()
    query = "SELECT complete_item(%s, %s, %s, %s, %s, %s)"
    with refusals(conn, user_id, item_id):
        completion_id = conn.execute(query, [item_id, new_id, request_key, done_on, at, closing]).fetchone()[0]
    if completion_id == new_id:
        note_done(conn, user_id, at, item_id, occurrence, closing, done_on)
    return Done(completion_id, completion_id == new_id) if completion_id else None


def drop(conn, user_id, item_id, at, *, see_private=True):
    with as_user(conn, user_id):
        return drop_in(conn, user_id, item_id, at, see_private=see_private)


def drop_in(conn, user_id, item_id, at, *, see_private=True):
    """None if nothing changed: only an open item is dropped. Without `see_private`, a private item is `NotFound`,
    and private waiters are released all the same and left out of the answer.
    """
    require_aware(at)
    require_user(conn, user_id)
    follow_up_store.lock_waits(conn, user_id)
    # Before any `follow_up` row: an edit of a waiter holds its item and then asks for that row.
    lock_items(conn, user_id, [item_id, *follow_up_store.waiting_on(conn, user_id, item_id)])
    require_visible_in(conn, user_id, item_id, see_private)
    if not conn.execute("SELECT drop_item(%s, %s)", [item_id, at]).fetchone()[0]:
        return None
    released = follow_up_store.release_in(conn, user_id, at, item_id)
    touch(conn, user_id, released, at)
    # One call for all of them, so `outbox` rows are locked once, in id order.
    outbox_store.mark_stale(conn, user_id, [item_id, *released], at)
    if not see_private:
        hidden = _private_of(conn, user_id, released)
        released = tuple(each for each in released if each not in hidden)
    return Dropped(released)


def undo_done(conn, user_id, item_id, completion_id, at):
    with as_user(conn, user_id):
        return undo_done_in(conn, user_id, item_id, completion_id, at)


def undo_done_in(conn, user_id, item_id, completion_id, at):
    """Whether it changed: undoing twice does nothing."""
    require_aware(at)
    require_user(conn, user_id)
    lock_item(conn, user_id, item_id)
    query = "SELECT 1 FROM completion WHERE user_id = %s AND id = %s AND item_id = %s"
    if not conn.execute(query, [user_id, completion_id, item_id]).fetchone():
        raise NotFound
    return _reopen(conn, user_id, item_id, completion_id, at)


def undo_drop(conn, user_id, item_id, at):
    with as_user(conn, user_id):
        return undo_drop_in(conn, user_id, item_id, at)


def undo_drop_in(conn, user_id, item_id, at):
    """Whether it changed."""
    require_aware(at)
    require_user(conn, user_id)
    lock_item(conn, user_id, item_id)
    return _reopen(conn, user_id, item_id, None, at)


def set_note(conn, user_id, completion_id, text):
    with as_user(conn, user_id):
        set_note_in(conn, user_id, completion_id, text)


def set_note_in(conn, user_id, completion_id, text):
    """Add or correct the note on a completion; blank clears it."""
    require_user(conn, user_id)
    query = "UPDATE completion SET note = %s WHERE user_id = %s AND id = %s"
    if not conn.execute(query, [clean_optional(text), user_id, completion_id]).rowcount:
        raise NotFound


def state_of(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> str:
    row = conn.execute("SELECT state FROM item WHERE user_id = %s AND id = %s", [user_id, item_id]).fetchone()
    if not row:
        raise NotFound
    return row[0]


def require_open(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> None:
    state = state_of(conn, user_id, item_id)
    if state != "open":
        raise NotOpen(state)


def require_visible_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, see_private: bool) -> None:
    """`NotFound` for a private item when `see_private` is False. A change asks after its locks."""
    if see_private:
        return
    query = "SELECT 1 FROM item WHERE user_id = %s AND id = %s AND NOT is_private"
    if not conn.execute(query, [user_id, item_id]).fetchone():
        raise NotFound


@contextmanager
def hiding_holder(conn: psycopg.Connection, user_id: uuid.UUID, see_private: bool) -> Iterator[None]:
    """A `HeldOpen` of a private holder leaves without its id when `see_private` is False. It goes around the
    savepoint of the change, so that the transaction can still be asked.
    """
    try:
        yield
    except HeldOpen as held:
        if see_private or not _private_of(conn, user_id, [held.item_id]):
            raise
        raise HeldOpen(None) from None


def _private_of(conn: psycopg.Connection, user_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
    query = "SELECT id FROM item WHERE user_id = %s AND id = ANY(%s) AND is_private"
    return {row[0] for row in conn.execute(query, [user_id, list(item_ids)])}


def lock_item(conn, user_id, item_id):
    """Held to the end of the transaction, so it outlives the savepoint of a refused call."""
    query = "SELECT 1 FROM item WHERE user_id = %s AND id = %s FOR NO KEY UPDATE"
    if not conn.execute(query, [user_id, item_id]).fetchone():
        raise NotFound


def lock_items(conn: psycopg.Connection, user_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> None:
    """In id order, so two changes to the same items cannot deadlock."""
    for item_id in sorted(set(item_ids)):
        lock_item(conn, user_id, item_id)


def touch(conn: psycopg.Connection, user_id: uuid.UUID, item_ids: Collection[uuid.UUID], at: datetime) -> None:
    """Move the version of items changed by an operation that writes no column of `item`."""
    require_aware(at)
    query = "UPDATE item SET updated_at = %s WHERE user_id = %s AND id = ANY(%s)"
    conn.execute(query, [at, user_id, list(item_ids)])


def _reopen(conn, user_id, item_id, completion_id, at):
    with refusals(conn, user_id, item_id):
        changed = conn.execute("SELECT reopen_item(%s, %s, %s)", [item_id, completion_id, at]).fetchone()[0]
    if changed:
        # A repeating item stays open, so the database function writes nothing on it.
        touch(conn, user_id, [item_id], at)
        occurrence = occurrences.occurrence_of(conn, user_id, item_id)
        if occurrence and completion_id:
            move_after_undo(conn, user_id, item_id, occurrence, completion_id)
        follow_up_store.recompute_in(conn, user_id, at, [item_id])
        outbox_store.mark_stale(conn, user_id, [item_id], at)
    return changed


def note_done(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    occurrence: occurrences.Occurrence | None,
    closing: date | None,
    done_on: date,
) -> None:
    """What follows a new completion: a repeating item goes on to its next date."""
    if occurrence:
        follow_up_store.lock_rows(conn, user_id, [item_id])
        follow_up_store.clear_pause(conn, user_id, item_id)
        _move_after_done(conn, user_id, item_id, occurrence, closing, done_on)
    follow_up_store.complete_in(conn, user_id, at, item_id)


def closing_of(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    occurrence: occurrences.Occurrence,
    done_on: date,
    today: date,
) -> date:
    """The occurrence that a done of `done_on` closes."""
    if occurrence.repeat.repeat_from == "done":
        return occurrence.day
    money = conn.execute("SELECT 1 FROM money WHERE user_id = %s AND item_id = %s", [user_id, item_id]).fetchone()
    closed = follow_up_store.closed_of(conn, user_id, item_id)
    return occurrence.repeat.closed_by(occurrence.day, done_on, today, closed, bool(money))


def _move_after_done(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    occurrence: occurrences.Occurrence,
    closing: date,
    done_on: date,
) -> None:
    repeat = occurrence.repeat
    if repeat.repeat_from == "date":
        following = repeat.next_date(closing, done_on, follow_up_store.closed_of(conn, user_id, item_id))
        # Done never moves the date back.
        occurrences.move_all(conn, user_id, item_id, occurrence, max(occurrence.day, following))
        return
    query = "SELECT 1 FROM completion WHERE user_id = %s AND item_id = %s AND undone_at IS NULL AND done_on > %s"
    if conn.execute(query, [user_id, item_id, done_on]).fetchone():
        return
    following = repeat.next_date(closing, done_on)
    if repeat.up_to is None:
        occurrences.move_all(conn, user_id, item_id, occurrence, following)
    else:
        due = repeat.due_after(done_on)
        occurrences.move_slack(conn, user_id, item_id, occurrence.dates, occurrence.zone, following, due)


def move_after_undo(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    occurrence: occurrences.Occurrence,
    completion_id: uuid.UUID,
) -> None:
    query = "SELECT done_on, recorded_at, occurrence_on FROM completion WHERE user_id = %s AND id = %s"
    done_on, recorded_at, closed_on = conn.execute(query, [user_id, completion_id]).fetchone()
    repeat = occurrence.repeat
    # A completion from before the item repeated closed no occurrence.
    if closed_on is None:
        return
    if repeat.repeat_from == "date":
        occurrences.move_all(conn, user_id, item_id, occurrence, min(occurrence.day, closed_on))
        return
    query = (
        "SELECT 1 FROM completion WHERE user_id = %s AND item_id = %s AND undone_at IS NULL"
        " AND (done_on, recorded_at) > (%s, %s)"
    )
    if conn.execute(query, [user_id, item_id, done_on, recorded_at]).fetchone():
        return
    if repeat.up_to is None:
        occurrences.move_all(conn, user_id, item_id, occurrence, closed_on)
    else:
        start = closed_on - occurrences.slack(repeat)
        occurrences.move_slack(conn, user_id, item_id, occurrence.dates, occurrence.zone, start, closed_on)
