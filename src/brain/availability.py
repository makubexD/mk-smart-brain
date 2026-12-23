"""When the user can be reminded, as stored (spec-availability.md). The rules are in `schedule`.

Every operation is a pair: `name` opens the user's transaction and `name_in` works inside one.
"""

import logging
import uuid
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import psycopg

from brain import items, schedule, settings
from brain.clock import require_aware
from brain.db.session import as_user, require_user
from brain.errors import NeedsConfirmation, NotFound
from brain.holidays import missing_years
from brain.lists import clean_optional

log = logging.getLogger(__name__)

KINDS = ("sleep", "work", "lunch")
DAY_KINDS = ("off", "work")
MOMENTS = ("free", "work", "office", "any")
_MINUTES_A_DAY = 24 * 60

settings.registry.declare(settings.Setting("lunch_is_personal", "bool", False, "availability"))
settings.registry.declare(settings.Setting("urgent_at_lunch", "bool", True, "availability"))


@dataclass(frozen=True)
class Added:
    id: uuid.UUID
    new: bool  # False when the same was saved already, and nothing was written


@dataclass(frozen=True)
class DayEntry:
    id: uuid.UUID
    kind: str
    first_day: date
    last_day: date
    # What the user wrote stays out of `repr`, here and below, so that logging gives nothing away.
    note: str | None = field(repr=False)


@dataclass(frozen=True)
class TripEntry:
    id: uuid.UUID
    first_day: date
    last_day: date
    name: str | None = field(repr=False)


@dataclass(frozen=True)
class Week:
    blocks: tuple[schedule.Block, ...]
    days: list[DayEntry]  # not over yet, as are the trips
    trips: list[TripEntry]
    next_holiday: tuple[date, str] | None
    missing_years: list[int]


@dataclass(frozen=True)
class ReviewEntry:
    item_id: uuid.UUID
    title: str = field(repr=False)
    due: tuple[date, date] | None


@dataclass(frozen=True)
class Review:
    """What a trip does to each open item."""

    paused: list[ReviewEntry]
    due_inside: list[ReviewEntry]  # not paused, and listed apart
    continues: list[ReviewEntry]


@contextmanager
def changing_schedule(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime) -> Iterator[None]:
    """Every write to the week, a day off or a trip goes through here, in a savepoint of its own.

    Two changes of one user take turns: the lock is held until the transaction ends.
    """
    require_aware(at)
    require_user(conn, user_id)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"schedule:{user_id}"])
        yield


def set_blocks(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, kind: str, blocks: Iterable[schedule.Block]
) -> None:
    """Replace every block of one kind. An empty list removes the kind."""
    with as_user(conn, user_id):
        set_blocks_in(conn, user_id, at, kind, blocks)


def set_blocks_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, kind: str, blocks: Iterable[schedule.Block]
) -> None:
    with changing_schedule(conn, user_id, at):
        blocks = tuple(blocks)  # read twice: checked, then saved
        _check_blocks(kind, blocks)
        conn.execute("DELETE FROM week_block WHERE user_id = %s AND kind = %s", [user_id, kind])
        for block in blocks:
            conn.execute(
                "INSERT INTO week_block (id, user_id, kind, weekdays, starts, ends) VALUES (%s, %s, %s, %s, %s, %s)",
                [uuid.uuid4(), user_id, kind, sorted(block.weekdays), block.starts, block.ends],
            )


def seed_week_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime) -> None:
    """The week a new user starts with."""
    for kind in KINDS:
        set_blocks_in(conn, user_id, at, kind, [block for block in schedule.PRESET if block.kind == kind])


def add_day(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    kind: str,
    first_day: date,
    last_day: date | None = None,
    note: str | None = None,
) -> Added:
    """A day off (`off`) or a work day (`work`), one day or a range."""
    with as_user(conn, user_id):
        return add_day_in(conn, user_id, at, kind, first_day, last_day, note)


def add_day_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    kind: str,
    first_day: date,
    last_day: date | None = None,
    note: str | None = None,
) -> Added:
    with changing_schedule(conn, user_id, at):
        if kind not in DAY_KINDS:
            raise ValueError("unknown kind of day")
        last_day = first_day if last_day is None else last_day
        _check_days(first_day, last_day)
        note = clean_optional(note)
        # The one that counts over any of these days.
        newest = conn.execute(
            "SELECT id, kind, first_day, last_day, created_at FROM day_change"
            " WHERE user_id = %s AND first_day <= %s AND last_day >= %s ORDER BY created_at DESC, id DESC LIMIT 1",
            [user_id, last_day, first_day],
        ).fetchone()
        if newest and newest[1:4] == (kind, first_day, last_day):
            return Added(newest[0], False)
        # Later than every change it overlaps, so that the one added last counts.
        created_at = max(at, newest[4] + timedelta(microseconds=1)) if newest else at
        change_id = uuid.uuid4()
        conn.execute(
            "INSERT INTO day_change (id, user_id, first_day, last_day, kind, note, created_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [change_id, user_id, first_day, last_day, kind, note, created_at],
        )
        return Added(change_id, True)


def remove_day(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, change_id: uuid.UUID) -> bool:
    """Whether there was one."""
    with as_user(conn, user_id):
        return remove_day_in(conn, user_id, at, change_id)


def remove_day_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, change_id: uuid.UUID) -> bool:
    with changing_schedule(conn, user_id, at):
        query = "DELETE FROM day_change WHERE user_id = %s AND id = %s"
        return bool(conn.execute(query, [user_id, change_id]).rowcount)


def add_trip(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, first_day: date, last_day: date, name: str | None = None
) -> Added:
    with as_user(conn, user_id):
        return add_trip_in(conn, user_id, at, first_day, last_day, name)


def add_trip_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, first_day: date, last_day: date, name: str | None = None
) -> Added:
    with changing_schedule(conn, user_id, at):
        _check_days(first_day, last_day)
        name = clean_optional(name)
        same = conn.execute(
            "SELECT id FROM trip WHERE user_id = %s AND first_day = %s AND last_day = %s LIMIT 1",
            [user_id, first_day, last_day],
        ).fetchone()
        if same:
            return Added(same[0], False)
        trip_id = uuid.uuid4()
        conn.execute(
            "INSERT INTO trip (id, user_id, first_day, last_day, name) VALUES (%s, %s, %s, %s, %s)",
            [trip_id, user_id, first_day, last_day, name],
        )
        return Added(trip_id, True)


def edit_trip(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    trip_id: uuid.UUID,
    first_day: date,
    last_day: date,
    name: str | None = None,
) -> None:
    """Set every field of a trip."""
    with as_user(conn, user_id):
        edit_trip_in(conn, user_id, at, trip_id, first_day, last_day, name)


def edit_trip_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    trip_id: uuid.UUID,
    first_day: date,
    last_day: date,
    name: str | None = None,
) -> None:
    with changing_schedule(conn, user_id, at):
        _check_days(first_day, last_day)
        query = "UPDATE trip SET first_day = %s, last_day = %s, name = %s WHERE user_id = %s AND id = %s"
        if not conn.execute(query, [first_day, last_day, clean_optional(name), user_id, trip_id]).rowcount:
            raise NotFound


def remove_trip(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, trip_id: uuid.UUID) -> bool:
    """Whether there was one."""
    with as_user(conn, user_id):
        return remove_trip_in(conn, user_id, at, trip_id)


def remove_trip_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, trip_id: uuid.UUID) -> bool:
    with changing_schedule(conn, user_id, at):
        query = "DELETE FROM trip WHERE user_id = %s AND id = %s"
        return bool(conn.execute(query, [user_id, trip_id]).rowcount)


def set_moment(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, item_id: uuid.UUID, moment: str | None
) -> None:
    """When the item may be reminded. None clears it, which means `free`."""
    with as_user(conn, user_id):
        set_moment_in(conn, user_id, at, item_id, moment)


def set_moment_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, item_id: uuid.UUID, moment: str | None
) -> None:
    with items.changing(conn, user_id, at, item_id):
        if moment is not None and moment not in MOMENTS:
            raise ValueError("unknown moment")
        conn.execute(
            "INSERT INTO item_availability (id, user_id, item_id, moment) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (user_id, item_id) DO UPDATE SET moment = EXCLUDED.moment",
            [uuid.uuid4(), user_id, item_id, moment],
        )


def set_needs_home(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    value: bool | None,
    trip_id: uuid.UUID | None = None,
    confirm: bool = False,
) -> None:
    """Whether the item pauses on a trip. `trip_id` is the trip whose review was tapped."""
    with as_user(conn, user_id):
        set_needs_home_in(conn, user_id, at, item_id, value, trip_id, confirm)


def set_needs_home_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    value: bool | None,
    trip_id: uuid.UUID | None = None,
    confirm: bool = False,
) -> None:
    require_aware(at)
    require_user(conn, user_id)
    if trip_id is None:
        with items.changing(conn, user_id, at, item_id):
            _save_needs_home(conn, user_id, at, item_id, value, trip_id, confirm)
    else:
        # The schedule first, then the item: `remove_trip` must not wait for us while we wait for it.
        with changing_schedule(conn, user_id, at), items.changing(conn, user_id, at, item_id):
            _save_needs_home(conn, user_id, at, item_id, value, trip_id, confirm)


def _save_needs_home(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    value: bool | None,
    trip_id: uuid.UUID | None,
    confirm: bool,
) -> None:
    if value is not None and type(value) is not bool:
        raise ValueError("needs home is true, false or empty")
    confirmed_trip_id = confirmed_due = None
    if trip_id is None:
        if confirm:
            raise ValueError("there is no trip to confirm")
    else:
        query = "SELECT last_day FROM trip WHERE user_id = %s AND id = %s"
        trip = conn.execute(query, [user_id, trip_id]).fetchone()
        if trip is None:
            raise NotFound
        if trip[0] < at.astimezone(_zone(conn, user_id)).date():
            raise ValueError("the trip has ended")
        due = _due(conn, user_id, item_id) if value else None
        if due:
            if not confirm:
                raise NeedsConfirmation(due)
            confirmed_trip_id, confirmed_due = trip_id, due[1]
    conn.execute(
        "INSERT INTO item_availability (id, user_id, item_id, needs_home, confirmed_trip_id, confirmed_due)"
        " VALUES (%s, %s, %s, %s, %s, %s)"
        " ON CONFLICT (user_id, item_id) DO UPDATE SET needs_home = EXCLUDED.needs_home,"
        " confirmed_trip_id = EXCLUDED.confirmed_trip_id, confirmed_due = EXCLUDED.confirmed_due",
        [uuid.uuid4(), user_id, item_id, value, confirmed_trip_id, confirmed_due],
    )


def item_rules(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> schedule.ItemRules:
    """What the rules need of an item. One with no record gets the defaults."""
    with as_user(conn, user_id):
        return item_rules_in(conn, user_id, item_id)


def item_rules_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> schedule.ItemRules:
    require_user(conn, user_id)
    row = conn.execute(
        "SELECT a.moment, a.needs_home, a.confirmed_trip_id, a.confirmed_due FROM item AS i"
        " LEFT JOIN item_availability AS a ON a.user_id = i.user_id AND a.item_id = i.id"
        " WHERE i.user_id = %s AND i.id = %s",
        [user_id, item_id],
    ).fetchone()
    if row is None:
        raise NotFound
    moment, needs_home, confirmed_trip_id, confirmed_due = row
    return schedule.ItemRules(moment, needs_home, _due(conn, user_id, item_id), confirmed_trip_id, confirmed_due)


def week(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, holidays: Mapping[date, str]) -> Week:
    """The week, and what is coming from the user's today on. `holidays` is `{date: name}`."""
    with as_user(conn, user_id):
        return week_in(conn, user_id, at, holidays)


def week_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, holidays: Mapping[date, str]) -> Week:
    require_aware(at)
    require_user(conn, user_id)
    today = at.astimezone(_zone(conn, user_id)).date()
    days = conn.execute(
        "SELECT id, kind, first_day, last_day, note FROM day_change WHERE user_id = %s AND last_day >= %s"
        " ORDER BY first_day, created_at, id",
        [user_id, today],
    )
    days = [DayEntry(*row) for row in days]
    trips = conn.execute(
        "SELECT id, first_day, last_day, name FROM trip WHERE user_id = %s AND last_day >= %s"
        " ORDER BY first_day, last_day, id",
        [user_id, today],
    )
    trips = [TripEntry(*row) for row in trips]
    coming = min((day for day in holidays if day >= today), default=None)
    return Week(
        _blocks(conn, user_id),
        days,
        trips,
        None if coming is None else (coming, holidays[coming]),
        missing_years(holidays, today),
    )


def load_calendar(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, holidays: Mapping[date, str]
) -> schedule.Calendar:
    """What the rules need of a user. The caller loads `holidays` once, with `holidays.load`."""
    with as_user(conn, user_id):
        return load_calendar_in(conn, user_id, at, holidays)


def load_calendar_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, holidays: Mapping[date, str]
) -> schedule.Calendar:
    # `ticker` bypasses row security, so every query here filters by the user.
    require_aware(at)
    require_user(conn, user_id)
    zone = _zone(conn, user_id)
    for year in missing_years(holidays, at.astimezone(zone).date()):
        log.warning("no national holidays listed for %s", year)
    day_changes = conn.execute(
        "SELECT kind, first_day, last_day, created_at, id FROM day_change WHERE user_id = %s"
        " ORDER BY created_at, id",
        [user_id],
    )
    day_changes = tuple(schedule.DayChange(*row) for row in day_changes)
    query = "SELECT id, first_day, last_day FROM trip WHERE user_id = %s ORDER BY first_day, id"
    trips = conn.execute(query, [user_id])
    return schedule.Calendar(
        zone,
        _blocks(conn, user_id),
        day_changes,
        tuple(schedule.Trip(*row) for row in trips),
        holidays,
        lunch_is_personal=settings.registry.value(conn, user_id, "lunch_is_personal"),
        urgent_at_lunch=settings.registry.value(conn, user_id, "urgent_at_lunch"),
    )


def _blocks(conn: psycopg.Connection, user_id: uuid.UUID) -> tuple[schedule.Block, ...]:
    """The user's blocks: sleep, work and lunch, each in the order of the week."""
    rows = conn.execute(
        "SELECT kind, weekdays, starts, ends FROM week_block WHERE user_id = %s"
        " ORDER BY array_position(%s, kind), weekdays, starts",
        [user_id, list(KINDS)],
    )
    return tuple(schedule.Block(kind, tuple(weekdays), starts, ends) for kind, weekdays, starts, ends in rows)


def review(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, trip_id: uuid.UUID) -> Review:
    """The open items in three lists: what the trip pauses, what falls due in it, and what goes on."""
    with as_user(conn, user_id):
        return review_in(conn, user_id, at, trip_id)


def review_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, trip_id: uuid.UUID) -> Review:
    require_aware(at)
    require_user(conn, user_id)
    query = "SELECT first_day, last_day FROM trip WHERE user_id = %s AND id = %s"
    row = conn.execute(query, [user_id, trip_id]).fetchone()
    if row is None:
        raise NotFound
    trip = schedule.Trip(trip_id, *row)
    zone = _zone(conn, user_id)
    rows = conn.execute(
        "SELECT i.id, i.title, a.moment, a.needs_home, a.confirmed_trip_id, a.confirmed_due,"
        " d.first_day, d.last_day, d.at FROM item AS i"
        " LEFT JOIN item_availability AS a ON a.user_id = i.user_id AND a.item_id = i.id"
        " LEFT JOIN item_date AS d ON d.user_id = i.user_id AND d.item_id = i.id AND d.role = 'due'"
        " WHERE i.user_id = %s AND i.state = 'open' ORDER BY i.created_at, i.id",
        [user_id],
    )
    found = Review([], [], [])
    for item_id, title, moment, needs_home, confirmed_trip_id, confirmed_due, *date_columns in rows:
        due = _due_days(*date_columns, zone)
        rules = schedule.ItemRules(moment, needs_home, due, confirmed_trip_id, confirmed_due)
        if schedule.pauses(trip, rules):
            part = found.paused
        elif due and due[0] <= trip.last_day and due[1] >= trip.first_day:
            part = found.due_inside
        else:
            part = found.continues
        part.append(ReviewEntry(item_id, title, due))
    return found


def _due(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> tuple[date, date] | None:
    """The `(first_day, last_day)` of the item's `due`, or None. A clock time is the user's day of it."""
    query = "SELECT first_day, last_day, at FROM item_date WHERE user_id = %s AND item_id = %s AND role = 'due'"
    row = conn.execute(query, [user_id, item_id]).fetchone()
    return None if row is None else _due_days(*row, _zone(conn, user_id))


def _due_days(
    first_day: date | None, last_day: date | None, instant: datetime | None, zone: ZoneInfo
) -> tuple[date, date] | None:
    """The `(first_day, last_day)` of a `due` row's columns, or None where there is no row."""
    if instant is not None:
        day = instant.astimezone(zone).date()
        return day, day
    return None if first_day is None else (first_day, last_day)


def _zone(conn: psycopg.Connection, user_id: uuid.UUID) -> ZoneInfo:
    name = conn.execute("SELECT timezone FROM app_user WHERE id = %s", [user_id]).fetchone()[0]
    return ZoneInfo(name)


def _check_days(first_day: date, last_day: date) -> None:
    # An exact type: datetime is a subclass of date.
    if not (type(first_day) is date and type(last_day) is date):
        raise ValueError("not a day")
    if first_day > last_day:
        raise ValueError("the range ends before it starts")


def _check_blocks(kind: str, blocks: tuple[schedule.Block, ...]) -> None:
    if kind not in KINDS:
        raise ValueError("unknown kind of block")
    taken = set()
    for block in blocks:
        if block.kind != kind:
            raise ValueError("a block of another kind")
        if not block.weekdays:
            raise ValueError("a block with no weekday")
        for weekday in block.weekdays:
            if type(weekday) is not int or not 1 <= weekday <= 7:
                raise ValueError("a weekday is a number from 1 to 7")
            if weekday in taken:
                raise ValueError("two blocks on one weekday")
            taken.add(weekday)
        if any(at.second or at.microsecond or at.tzinfo for at in (block.starts, block.ends)):
            raise ValueError("a time is in hours and minutes, with no zone")
        if block.starts == block.ends:
            raise ValueError("a block starts and ends at the same time")
    if kind == "sleep":
        _check_awake(blocks)


def _check_awake(blocks: tuple[schedule.Block, ...]) -> None:
    """Some minute of every day is left awake, also after the tail of the night before."""
    by_weekday = {weekday: block for block in blocks for weekday in block.weekdays}
    for weekday in range(1, 8):
        asleep = set()
        today, before = by_weekday.get(weekday), by_weekday.get((weekday - 2) % 7 + 1)
        if today:
            starts, ends = _minute(today.starts), _minute(today.ends)
            asleep.update(range(starts, ends if starts < ends else _MINUTES_A_DAY))
        if before and before.starts > before.ends:
            asleep.update(range(_minute(before.ends)))
        if len(asleep) == _MINUTES_A_DAY:
            raise ValueError("no minute of a day would be left awake")


def _minute(at: time) -> int:
    return at.hour * 60 + at.minute
