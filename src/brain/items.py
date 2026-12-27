"""Items: what the user has to do or remember (spec-items.md).

Every operation is a pair: `name` opens the user's transaction and `name_in` works inside one.
Changing an item's state is not here: see `states`.
"""

import unicodedata
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime

import psycopg

from brain import follow_up_store, occurrences, outbox_store
from brain.clock import require_aware
from brain.db.session import as_user, require_user
from brain.errors import NotFound, refusals
from brain.lists import MAX_NAME, MAX_TEXT, check_text, clean_name, clean_optional, clean_words

DATE_ROLES = ("start", "due", "on")
PERSON_ROLES = ("counterparty", "from", "for", "with")
PROOFS = ("none", "ask", "required")
# What `edit` accepts: not the state, and not the source.
_CONTENT = ("title", "note", "category_id", "project_id", "is_private", "urgent", "proof", "also_called")


@dataclass(frozen=True)
class Day:
    """A day, or a range of days. It does not move when the time zone changes."""

    first: date
    last: date


@dataclass(frozen=True)
class At:
    """A clock time."""

    instant: datetime

    def __post_init__(self):
        if self.instant.utcoffset() is None:
            raise ValueError("the instant has no time zone")


@dataclass(frozen=True)
class Created:
    item_id: uuid.UUID
    new: bool  # False on a repeat of the same source message: add nothing to it


def source_key(channel, message_id, position):
    """What makes a repeat of the same message recognisable."""
    return f"{channel}:{message_id}:{position}"


def create(conn, user_id, at, title, **fields):
    with as_user(conn, user_id):
        return create_in(conn, user_id, at, title, **fields)


def create_in(
    conn,
    user_id,
    at,
    title,
    *,
    note=None,
    category_id=None,
    project_id=None,
    is_private=False,
    urgent=False,
    proof="none",
    also_called=(),
    source_text="",
    source_key=None,
    dates=None,
    people=(),
):
    """`dates` is {role: Day or At}; `people` is (person_id, role) pairs. A blank title takes `source_text`."""
    require_aware(at)
    check_text(source_text)
    if source_key is not None:
        check_text(source_key, MAX_NAME)
    content = _clean(
        title=(title or "").strip() or source_text,
        note=note,
        category_id=category_id,
        project_id=project_id,
        is_private=is_private,
        urgent=urgent,
        proof=proof,
        also_called=also_called,
    )
    date_rows = [(_date_role(role), *_date_columns(value)) for role, value in (dates or {}).items()]
    people = list(dict.fromkeys((person_id, _person_role(role)) for person_id, role in people))
    require_user(conn, user_id)

    item_id = uuid.uuid4()
    try:
        with conn.transaction():
            inserted = conn.execute(
                "INSERT INTO item (id, user_id, title, note, category_id, project_id, is_private, urgent, proof,"
                " also_called, source_text, source_key, created_at, updated_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (user_id, source_key) DO NOTHING",
                [item_id, user_id, *(content[column] for column in _CONTENT), source_text, source_key, at, at],
            )  # fmt: skip
            if not inserted.rowcount:
                query = "SELECT id FROM item WHERE user_id = %s AND source_key = %s"
                return Created(conn.execute(query, [user_id, source_key]).fetchone()[0], False)
            for row in date_rows:
                _insert_date(conn, user_id, item_id, *row)
            for person_id, role in people:
                _insert_person(conn, user_id, item_id, person_id, role)
            follow_up_store.create_in(conn, user_id, at, item_id)
            follow_up_store.recompute_in(conn, user_id, at, [item_id])
    except psycopg.errors.ForeignKeyViolation:
        raise NotFound from None
    return Created(item_id, True)


def edit(conn, user_id, item_id, at, **fields):
    with as_user(conn, user_id):
        edit_in(conn, user_id, item_id, at, **fields)


def edit_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, **fields: object) -> None:
    """Change the content fields given."""
    if not fields or set(fields) - set(_CONTENT):
        raise ValueError(f"only these can be edited: {', '.join(_CONTENT)}")
    fields = _clean(**fields)
    with changing(conn, user_id, at, item_id):
        query = "SELECT is_private FROM item WHERE user_id = %s AND id = %s"
        locking = fields.get("is_private", False) and not conn.execute(query, [user_id, item_id]).fetchone()[0]
        changes = ", ".join(f"{column} = %s" for column in fields)
        query = f"UPDATE item SET {changes} WHERE user_id = %s AND id = %s"  # noqa: S608  column names checked against _CONTENT
        conn.execute(query, [*fields.values(), user_id, item_id])
    if locking:
        # A button already sent may carry the title in its link.
        outbox_store.mark_stale(conn, user_id, [item_id], at)


def add_note(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, line: str) -> None:
    with as_user(conn, user_id):
        add_note_in(conn, user_id, item_id, at, line)


def add_note_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, line: str) -> None:
    """Add a line under the note; it is the note when there is none."""
    line = clean_name(one_line(line), MAX_TEXT)
    require_user(conn, user_id)
    # Locked before it is read, so that two lines added at once are both kept.
    query = "SELECT note FROM item WHERE user_id = %s AND id = %s FOR NO KEY UPDATE"
    row = conn.execute(query, [user_id, item_id]).fetchone()
    if row is None:
        raise NotFound
    edit_in(conn, user_id, item_id, at, note=line if row[0] is None else f"{row[0]}\n{line}")


def one_line(text: str) -> str:
    """An added line as the note stores it, so that its undo finds the same hash."""
    return unicodedata.normalize("NFC", " ".join(text.splitlines()).strip())


def set_date(conn, user_id, item_id, at, role, value):
    with as_user(conn, user_id):
        set_date_in(conn, user_id, item_id, at, role, value)


def set_date_in(conn, user_id, item_id, at, role, value):
    """Set the date of a role to a Day or an At; None removes it."""
    role = _date_role(role)
    columns = None if value is None else _date_columns(value)
    with changing(conn, user_id, at, item_id):
        _check_not_repeating(conn, user_id, item_id, role, columns)
        query = "DELETE FROM item_date WHERE user_id = %s AND item_id = %s AND role = %s"
        conn.execute(query, [user_id, item_id, role])
        if columns:
            _insert_date(conn, user_id, item_id, role, *columns)


def _check_not_repeating(conn, user_id, item_id, role, columns):
    """The date that repeats is moved by done and by `follow_up`, and no other date takes its place."""
    occurrence = occurrences.occurrence_of(conn, user_id, item_id)
    if not occurrence:
        return
    ranks_above = occurrences.ROLES.index(role) < occurrences.ROLES.index(occurrence.role)
    if role == occurrence.role or (columns and ranks_above):
        raise ValueError("the date of a repeating item changes with its repeat")


def add_person(conn, user_id, item_id, at, person_id, role):
    with as_user(conn, user_id):
        add_person_in(conn, user_id, item_id, at, person_id, role)


def add_person_in(conn, user_id, item_id, at, person_id, role):
    role = _person_role(role)
    with changing(conn, user_id, at, item_id), refusals(conn, user_id, item_id):
        _insert_person(conn, user_id, item_id, person_id, role)


def remove_person(conn, user_id, item_id, at, person_id, role):
    with as_user(conn, user_id):
        remove_person_in(conn, user_id, item_id, at, person_id, role)


def remove_person_in(conn, user_id, item_id, at, person_id, role):
    role = _person_role(role)
    with changing(conn, user_id, at, item_id):
        conn.execute(
            "DELETE FROM item_person WHERE user_id = %s AND item_id = %s AND person_id = %s AND role = %s",
            [user_id, item_id, person_id, role],
        )


def link(conn, user_id, item_id, at, other_id):
    with as_user(conn, user_id):
        link_in(conn, user_id, item_id, at, other_id)


def link_in(conn, user_id, item_id, at, other_id):
    """Relate two items. The pair is stored once and shown on both."""
    if item_id == other_id:
        raise ValueError("an item is not linked to itself")
    with changing(conn, user_id, at, item_id, other_id):
        conn.execute(
            "INSERT INTO item_link (id, user_id, item_a, item_b) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (user_id, item_a, item_b) DO NOTHING",
            [uuid.uuid4(), user_id, *sorted([item_id, other_id])],
        )


def unlink(conn, user_id, item_id, at, other_id):
    with as_user(conn, user_id):
        unlink_in(conn, user_id, item_id, at, other_id)


def unlink_in(conn, user_id, item_id, at, other_id):
    with changing(conn, user_id, at, item_id, other_id):
        conn.execute(
            "DELETE FROM item_link WHERE user_id = %s AND item_a = %s AND item_b = %s",
            [user_id, *sorted([item_id, other_id])],
        )


@contextmanager
def changing(conn, user_id, at, *item_ids):
    """Every change to an existing item goes through here, in a savepoint of its own.

    Updating the items first locks them, so two changes to one item take turns, and finds out
    whether they are the user's before anything else is touched. A change is a response to the item's
    reminders, and moves the next one.
    """
    require_aware(at)
    require_user(conn, user_id)
    try:
        with conn.transaction():
            # In id order, so two changes to the same pair cannot deadlock.
            for item_id in sorted(set(item_ids)):
                query = "UPDATE item SET updated_at = %s WHERE user_id = %s AND id = %s"
                if not conn.execute(query, [at, user_id, item_id]).rowcount:
                    raise NotFound
            yield
            follow_up_store.respond_in(conn, user_id, at, set(item_ids))
    except psycopg.errors.ForeignKeyViolation:
        raise NotFound from None


def _clean(**fields):
    """Content fields as they are stored."""
    if "title" in fields:
        fields["title"] = clean_name(fields["title"] or "", MAX_TEXT)
    if "note" in fields:
        fields["note"] = clean_optional(fields["note"])
    if "also_called" in fields:
        fields["also_called"] = clean_words(fields["also_called"])
    if "proof" in fields and fields["proof"] not in PROOFS:
        raise ValueError("unknown proof")
    for flag in ("is_private", "urgent"):
        if flag in fields and type(fields[flag]) is not bool:
            raise ValueError(f"{flag} is true or false")
    return fields


def _date_role(role):
    if role not in DATE_ROLES:
        raise ValueError("unknown date role")
    return role


def _person_role(role):
    if role not in PERSON_ROLES:
        raise ValueError("unknown person role")
    return role


def _date_columns(value):
    """(first_day, last_day, at) of a Day or an At."""
    if isinstance(value, At):
        return None, None, value.instant
    # An exact type: datetime is a subclass of date.
    if not (isinstance(value, Day) and type(value.first) is date and type(value.last) is date):
        raise ValueError("a date is a Day or an At")
    if value.first > value.last:
        raise ValueError("the range ends before it starts")
    return value.first, value.last, None


def _insert_date(conn, user_id, item_id, role, first_day, last_day, instant):
    conn.execute(
        "INSERT INTO item_date (id, user_id, item_id, role, first_day, last_day, at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s)",
        [uuid.uuid4(), user_id, item_id, role, first_day, last_day, instant],
    )


def _insert_person(conn, user_id, item_id, person_id, role):
    conn.execute(
        "INSERT INTO item_person (id, user_id, item_id, person_id, role) VALUES (%s, %s, %s, %s, %s)"
        " ON CONFLICT (user_id, item_id, person_id, role) DO NOTHING",
        [uuid.uuid4(), user_id, item_id, person_id, role],
    )
