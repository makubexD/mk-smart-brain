"""Items: what the user has to do or remember (spec-items.md).

Every operation is a pair: `name` opens the user's transaction and `name_in` works inside one.
Changing an item's state is not here: see `states`.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime

import psycopg

from brain.db.session import as_user, require_user
from brain.errors import NotFound
from brain.lists import clean_name, clean_optional, clean_words

DATE_ROLES = ("start", "due", "on")
PERSON_ROLES = ("counterparty", "from", "for", "with")
PROOFS = ("none", "ask", "required")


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
    title = clean_name((title or "").strip() or source_text)
    note, also_called = clean_optional(note), clean_words(also_called)
    if proof not in PROOFS:
        raise ValueError("unknown proof")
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
                [item_id, user_id, title, note, category_id, project_id, is_private, urgent, proof,
                 also_called, source_text, source_key, at, at],
            )  # fmt: skip
            if not inserted.rowcount:
                query = "SELECT id FROM item WHERE user_id = %s AND source_key = %s"
                return Created(conn.execute(query, [user_id, source_key]).fetchone()[0], False)
            for row in date_rows:
                _insert_date(conn, user_id, item_id, *row)
            for person_id, role in people:
                _insert_person(conn, user_id, item_id, person_id, role)
    except psycopg.errors.ForeignKeyViolation:
        raise NotFound from None
    return Created(item_id, True)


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
        "INSERT INTO item_person (id, user_id, item_id, person_id, role) VALUES (%s, %s, %s, %s, %s)",
        [uuid.uuid4(), user_id, item_id, person_id, role],
    )
