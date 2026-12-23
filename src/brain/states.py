"""Done, drop and undo (spec-items.md section 4). The database functions make the change.

Every operation is a pair: `name` opens the user's transaction and `name_in` works inside one.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from zoneinfo import ZoneInfo

from brain import follow_up_store
from brain.clock import require_aware
from brain.db.session import as_user, require_user
from brain.errors import NotFound, refusals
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
    new_id = uuid.uuid4()
    query = "SELECT complete_item(%s, %s, %s, %s, %s, NULL)"
    with refusals(conn, user_id, item_id):
        completion_id = conn.execute(query, [item_id, new_id, request_key, done_on, at]).fetchone()[0]
    if completion_id == new_id:
        follow_up_store.complete_in(conn, user_id, at, item_id)
    return Done(completion_id, completion_id == new_id) if completion_id else None


def drop(conn, user_id, item_id, at):
    with as_user(conn, user_id):
        return drop_in(conn, user_id, item_id, at)


def drop_in(conn, user_id, item_id, at):
    """None if nothing changed: only an open item is dropped."""
    require_aware(at)
    require_user(conn, user_id)
    follow_up_store.lock_waits(conn, user_id)
    _check_item(conn, user_id, item_id)
    if not conn.execute("SELECT drop_item(%s, %s)", [item_id, at]).fetchone()[0]:
        return None
    return Dropped(follow_up_store.release_in(conn, user_id, at, item_id))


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


def _check_item(conn, user_id, item_id):
    if not conn.execute("SELECT 1 FROM item WHERE user_id = %s AND id = %s", [user_id, item_id]).fetchone():
        raise NotFound


def lock_item(conn, user_id, item_id):
    """Held to the end of the transaction, so it outlives the savepoint of a refused call."""
    query = "SELECT 1 FROM item WHERE user_id = %s AND id = %s FOR UPDATE"
    if not conn.execute(query, [user_id, item_id]).fetchone():
        raise NotFound


def _reopen(conn, user_id, item_id, completion_id, at):
    with refusals(conn, user_id, item_id):
        changed = conn.execute("SELECT reopen_item(%s, %s, %s)", [item_id, completion_id, at]).fetchone()[0]
    if changed:
        follow_up_store.recompute_in(conn, user_id, at, [item_id])
    return changed
