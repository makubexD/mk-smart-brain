"""What the user reads: one item with everything on it, or a list of items (spec-items.md).

Every operation is a pair: `name` opens the user's transaction and `name_in` works inside one.
"""

import re
import uuid
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import psycopg

from brain import lists
from brain.calendar_store import zone_of
from brain.clock import require_aware
from brain.db.session import as_user, require_user
from brain.errors import NotFound
from brain.items import At, Day

_STATES = ("open", "done", "dropped", "closed")
_COLUMNS = (
    "id", "title", "note", "state", "closed_at", "category_id", "project_id", "is_private", "urgent", "proof",
    "also_called", "source_text", "created_at", "updated_at",
)  # fmt: skip
_SELECT = "SELECT " + ", ".join(f"i.{column}" for column in _COLUMNS) + " FROM item AS i"  # noqa: S608  SQL fragments written in this module
# The first and last day of a date `d`; a clock time counts as its day in the user's zone.
_FIRST = "coalesce(d.first_day, (d.at AT TIME ZONE %(zone)s)::date)"
_LAST = "coalesce(d.last_day, (d.at AT TIME ZONE %(zone)s)::date)"
# The item's date is its `due`, else `on`, else `start`: its first day is `k.day`.
_DATE_KEY = (
    f" LEFT JOIN LATERAL (SELECT {_FIRST} AS day FROM item_date AS d"  # noqa: S608  SQL fragments written in this module
    " WHERE d.user_id = i.user_id AND d.item_id = i.id"
    " ORDER BY array_position(ARRAY['due', 'on', 'start'], d.role) LIMIT 1) AS k ON true"
)
_NOT_HELD = (
    "NOT EXISTS (SELECT FROM item_balance AS b"
    " WHERE b.user_id = i.user_id AND b.item_id = i.id AND b.direction = 'held')"
)
# The rule of a read that may not see private items.
_PUBLIC = "NOT i.is_private"
# The rule of `is_overdue`, for one row of `item_date`.
_PASSED = "d.role = 'due' AND coalesce(d.at < %(at)s, d.last_day < %(today)s)"
# The rule of `is_dated_today`, for one row of `item_date`: of `start` only its first day counts.
_DATED_TODAY = f"{_FIRST} <= %(today)s AND CASE d.role WHEN 'start' THEN {_FIRST} ELSE {_LAST} END >= %(today)s"
# What «Hoy» holds: any one of these.
_OF_TODAY = (
    # Overdue, or dated today.
    "EXISTS (SELECT FROM item_date AS d WHERE d.user_id = i.user_id AND d.item_id = i.id"
    f" AND (({_PASSED}) OR ({_DATED_TODAY})))",
    "EXISTS (SELECT FROM follow_up AS f WHERE f.user_id = i.user_id AND f.item_id = i.id"
    " AND f.next_fire_at < %(tomorrow)s)",
    # Still queued for today (a held row waits until `next_try_at`), or reminded today and not answered since.
    "EXISTS (SELECT FROM outbox AS o"
    " LEFT JOIN follow_up AS f ON f.user_id = o.user_id AND f.item_id = o.item_id"
    " WHERE o.user_id = i.user_id AND o.item_id = i.id AND o.kind IN ('reminder', 'ask', 'turn')"
    " AND ((o.status = 'pending' AND coalesce(o.next_try_at, o.scheduled_for) < %(tomorrow)s)"
    " OR (o.status IN ('sent', 'merged') AND o.delivered_at >= %(starts)s AND o.delivered_at < %(tomorrow)s"
    " AND (f.last_response_at IS NULL OR f.last_response_at < o.delivered_at))))",
)


@dataclass(frozen=True)
class Item:
    id: uuid.UUID
    # What the user wrote stays out of `repr`, so that logging an item gives nothing away.
    title: str = field(repr=False)
    note: str | None = field(repr=False)
    state: str
    closed_at: datetime | None
    category_id: uuid.UUID | None
    project_id: uuid.UUID | None
    is_private: bool
    urgent: bool
    proof: str
    also_called: list[str] = field(repr=False)
    source_text: str = field(repr=False)
    created_at: datetime
    updated_at: datetime
    dates: dict  # {role: Day or At}
    people: list  # (person_id, role)
    overdue: bool | None = None  # only a list, which knows the instant, says


@dataclass(frozen=True)
class Completion:
    id: uuid.UUID
    done_on: date
    note: str | None = field(repr=False)
    recorded_at: datetime
    undone_at: datetime | None


@dataclass(frozen=True)
class View:
    item: Item
    category: lists.Entry | None
    project: lists.Entry | None
    people: list  # (lists.Entry, role)
    links: list  # Item
    completions: list  # Completion, the undone ones too
    mentions: list  # Item: open, not linked, and naming this one


def _visible(see_private):
    """The condition to add to a WHERE on `item AS i`."""
    return "" if see_private else f" AND {_PUBLIC}"


def is_overdue(item, zone, at):
    """Open, and its `due` has passed in the zone named `zone`. Derived, never stored."""
    due = item.dates.get("due")
    if item.state != "open" or due is None:
        return False
    if isinstance(due, At):
        return due.instant < at
    return due.last < at.astimezone(ZoneInfo(zone)).date()


def is_dated_today(item: Item, zone: ZoneInfo, today: date) -> bool:
    """Whether a date of the item touches `today`; of `start` only its first day counts."""
    for role, dated in item.dates.items():
        if isinstance(dated, At):
            first = last = dated.instant.astimezone(zone).date()
        else:
            first, last = dated.first, dated.first if role == "start" else dated.last
        if first <= today <= last:
            return True
    return False


def get(conn, user_id, item_id, *, see_private=True):
    with as_user(conn, user_id):
        return get_in(conn, user_id, item_id, see_private=see_private)


def item_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, *, see_private: bool = True) -> Item:
    """The item alone, without the rest of its view."""
    require_user(conn, user_id)
    tail = f" WHERE i.user_id = %(user)s AND i.id = %(item)s{_visible(see_private)}"
    found = _items(conn, user_id, tail, {"item": item_id})
    if not found:
        raise NotFound
    return found[0]


def linked_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, *, see_private: bool = True
) -> list[Item]:
    """The items linked to this one, whatever their state."""
    require_user(conn, user_id)
    return _items(
        conn,
        user_id,
        " JOIN item_link AS l ON l.user_id = i.user_id"
        " AND ((l.item_a = %(item)s AND l.item_b = i.id) OR (l.item_b = %(item)s AND l.item_a = i.id))"
        f" WHERE i.user_id = %(user)s{_visible(see_private)} ORDER BY i.created_at, i.id",
        {"item": item_id},
    )


def get_in(conn, user_id, item_id, *, see_private=True):
    item = item_in(conn, user_id, item_id, see_private=see_private)

    def entries(kind):
        return {entry.id: entry for entry in lists.entries_in(conn, user_id, kind, archived=True)}

    people = entries("person")
    linked = linked_in(conn, user_id, item_id, see_private=see_private)
    completions = conn.execute(
        "SELECT id, done_on, note, recorded_at, undone_at FROM completion"
        " WHERE user_id = %s AND item_id = %s ORDER BY recorded_at, id",
        [user_id, item_id],
    )
    return View(
        item=item,
        category=entries("category").get(item.category_id),
        project=entries("project").get(item.project_id),
        people=[(people[person_id], role) for person_id, role in item.people],
        links=linked,
        completions=[Completion(*row) for row in completions],
        mentions=_mentions(conn, user_id, item, {other.id for other in linked}, see_private),
    )


def listing(conn, user_id, at, **filters):
    with as_user(conn, user_id):
        return listing_in(conn, user_id, at, **filters)


def listing_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    *,
    state: str = "open",
    category_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    person_id: uuid.UUID | None = None,
    between: tuple[date, date] | None = None,
    without_held: bool = False,
    exclude: Collection[uuid.UUID] = (),
    see_private: bool = True,
    limit: int | None = None,
    offset: int = 0,
) -> list[Item]:
    """Open items by date, undated last; closed ones by when they closed, newest first.

    `closed` is done and dropped together. `between` is a pair of days and keeps the items with a date touching it.
    `without_held` leaves out the open items that hold money for someone, `exclude` the items of those ids.
    Without `see_private`, a private item does not exist: here and in every read of this module.
    """
    require_aware(at)
    where, params = _filtered(
        conn,
        user_id,
        state=state,
        category_id=category_id,
        project_id=project_id,
        person_id=person_id,
        between=between,
        without_held=without_held,
        exclude=exclude,
        see_private=see_private,
    )
    join, order = "", "i.closed_at DESC, i.id"
    if state == "open":
        join, order = _DATE_KEY, "k.day NULLS LAST, i.created_at, i.id"
    return _listed(conn, user_id, at, join, where, order, params | {"limit": limit, "offset": offset})


def count(conn: psycopg.Connection, user_id: uuid.UUID, **filters: Any) -> int:
    with as_user(conn, user_id):
        return count_in(conn, user_id, **filters)


def count_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    *,
    state: str = "open",
    category_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    person_id: uuid.UUID | None = None,
    between: tuple[date, date] | None = None,
    without_held: bool = False,
    exclude: Collection[uuid.UUID] = (),
    see_private: bool = True,
) -> int:
    """How many items `listing_in` finds with the same filters."""
    where, params = _filtered(
        conn,
        user_id,
        state=state,
        category_id=category_id,
        project_id=project_id,
        person_id=person_id,
        between=between,
        without_held=without_held,
        exclude=exclude,
        see_private=see_private,
    )
    return _count(conn, where, params)


def today(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, **options: Any) -> list[Item]:
    with as_user(conn, user_id):
        return today_in(conn, user_id, at, **options)


def today_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    *,
    without_held: bool = False,
    see_private: bool = True,
    limit: int | None = None,
    offset: int = 0,
) -> list[Item]:
    """The open items of the user's day at `at`: overdue, then dated today, then the rest, each by date."""
    where, params = _of_today(conn, user_id, at, without_held, see_private)
    has_date = "EXISTS (SELECT FROM item_date AS d WHERE d.user_id = i.user_id AND d.item_id = i.id AND "
    group = f"CASE WHEN {has_date}{_PASSED}) THEN 0 WHEN {has_date}{_DATED_TODAY}) THEN 1 ELSE 2 END"
    order = f"{group}, k.day NULLS LAST, i.created_at, i.id"
    return _listed(conn, user_id, at, _DATE_KEY, where, order, params | {"limit": limit, "offset": offset})


def count_today(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, **options: Any) -> int:
    with as_user(conn, user_id):
        return count_today_in(conn, user_id, at, **options)


def count_today_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, *, without_held: bool = False, see_private: bool = True
) -> int:
    """How many items `today_in` finds."""
    where, params = _of_today(conn, user_id, at, without_held, see_private)
    return _count(conn, where, params)


def _filtered(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    *,
    state: str,
    category_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    person_id: uuid.UUID | None,
    between: tuple[date, date] | None,
    without_held: bool,
    exclude: Collection[uuid.UUID] = (),
    see_private: bool = True,
) -> tuple[list[str], dict[str, Any]]:
    """The conditions on `item AS i` that the filters ask for, and their parameters."""
    if state not in _STATES:
        raise ValueError("unknown state")
    if between and between[0] > between[1]:
        raise ValueError("the range ends before it starts")
    require_user(conn, user_id)

    where = ["i.user_id = %(user)s", "i.state = ANY(%(states)s)"]
    states = ["done", "dropped"] if state == "closed" else [state]
    params = {"user": user_id, "states": states, "zone": zone_of(conn, user_id).key}
    if category_id:
        where.append("i.category_id = %(category)s")
        params["category"] = category_id
    if project_id:
        where.append("i.project_id = %(project)s")
        params["project"] = project_id
    if person_id:
        where.append(
            "EXISTS (SELECT FROM item_person AS p"
            " WHERE p.user_id = i.user_id AND p.item_id = i.id AND p.person_id = %(person)s)"
        )
        params["person"] = person_id
    if between:
        where.append(
            "EXISTS (SELECT FROM item_date AS d WHERE d.user_id = i.user_id AND d.item_id = i.id"
            f" AND {_FIRST} <= %(last)s AND {_LAST} >= %(first)s)"
        )
        params["first"], params["last"] = between
    if without_held and state == "open":
        where.append(_NOT_HELD)
    if exclude:
        where.append("i.id <> ALL(%(exclude)s)")
        params["exclude"] = list(exclude)
    if not see_private:
        where.append(_PUBLIC)
    return where, params


def _of_today(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, without_held: bool, see_private: bool
) -> tuple[list[str], dict[str, Any]]:
    require_aware(at)
    where, params = _filtered(
        conn,
        user_id,
        state="open",
        category_id=None,
        project_id=None,
        person_id=None,
        between=None,
        without_held=without_held,
        see_private=see_private,
    )
    zone = ZoneInfo(params["zone"])
    day = at.astimezone(zone).date()
    starts, tomorrow = (datetime.combine(each, time(0), zone) for each in (day, day + timedelta(days=1)))
    params |= {"at": at, "today": day, "starts": starts, "tomorrow": tomorrow}
    return [*where, f"({' OR '.join(_OF_TODAY)})"], params


def _count(conn: psycopg.Connection, where: list[str], params: dict[str, Any]) -> int:
    return conn.execute(f"SELECT count(*) FROM item AS i WHERE {' AND '.join(where)}", params).fetchone()[0]  # noqa: S608  SQL fragments written in this module


def _listed(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    join: str,
    where: list[str],
    order: str,
    params: dict[str, Any],
) -> list[Item]:
    tail = f"{join} WHERE {' AND '.join(where)} ORDER BY {order} LIMIT %(limit)s OFFSET %(offset)s"
    return [replace(item, overdue=is_overdue(item, params["zone"], at)) for item in _items(conn, user_id, tail, params)]


def _items(conn, user_id, tail, params):
    """The items a query finds, in its order, their dates and people read in one query each."""
    rows = conn.execute(_SELECT + tail, params | {"user": user_id}).fetchall()
    dates = {row[0]: {} for row in rows}
    people = {row[0]: [] for row in rows}
    if rows:
        query = "SELECT item_id, role, first_day, last_day, at FROM item_date WHERE user_id = %s AND item_id = ANY(%s)"
        for item_id, role, first_day, last_day, instant in conn.execute(query, [user_id, list(dates)]):
            dates[item_id][role] = At(instant) if instant else Day(first_day, last_day)
        query = (
            "SELECT item_id, person_id, role FROM item_person WHERE user_id = %s AND item_id = ANY(%s)"
            " ORDER BY role, person_id"
        )
        for item_id, person_id, role in conn.execute(query, [user_id, list(people)]):
            people[item_id].append((person_id, role))
    return [Item(**dict(zip(_COLUMNS, row, strict=True)), dates=dates[row[0]], people=people[row[0]]) for row in rows]


def _mentions(conn, user_id, item, linked, see_private=True):
    """The other open items, not linked, whose title or note contains this one's title or word."""
    # Without the punctuation around it: «¿Renovar DNI?» is named by «renovar dni».
    wanted = [re.sub(r"^\W+|\W+$", "", lists.normalise(word)) for word in [item.title, *item.also_called]]
    # A word with no letter or digit would be found anywhere.
    patterns = [rf"(?<!\w){re.escape(word)}(?!\w)" for word in wanted if any(map(str.isalnum, word))]
    if not patterns:
        return []
    pattern = re.compile("|".join(patterns))
    others = _items(
        conn,
        user_id,
        f" WHERE i.user_id = %(user)s AND i.state = 'open' AND i.id <> %(item)s{_visible(see_private)}"
        " ORDER BY i.created_at, i.id",
        {"item": item.id},
    )

    def named_in(other):
        return any(pattern.search(lists.normalise(text)) for text in (other.title, other.note or ""))

    return [other for other in others if other.id not in linked and named_in(other)]
