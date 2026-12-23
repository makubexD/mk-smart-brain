"""What the rules need of a user and of an item, read from the database.

`ticker` bypasses row security, so every query here filters by the user.
"""

import functools
import logging
import uuid
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg

from brain import schedule, settings
from brain.clock import require_aware
from brain.db.session import require_user
from brain.errors import NotFound
from brain.holidays import missing_years

log = logging.getLogger(__name__)

KINDS = ("sleep", "work", "lunch")

settings.registry.declare(settings.Setting("lunch_is_personal", "bool", False, "availability"))
settings.registry.declare(settings.Setting("urgent_at_lunch", "bool", True, "availability"))


@functools.cache
def _warn_missing_year(year: int) -> None:
    """Once per process."""
    log.warning("no national holidays listed for %s", year)


def forget_missing_years() -> None:
    """So that the next load warns again."""
    _warn_missing_year.cache_clear()


def load_calendar_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, holidays: Mapping[date, str]
) -> schedule.Calendar:
    require_aware(at)
    require_user(conn, user_id)
    zone = zone_of(conn, user_id)
    today = at.astimezone(zone).date()
    for year in missing_years(holidays, today):
        _warn_missing_year(year)
    # What ended before yesterday changes no answer from now on.
    yesterday = today - timedelta(days=1)
    day_changes = conn.execute(
        "SELECT kind, first_day, last_day, created_at, id FROM day_change WHERE user_id = %s AND last_day >= %s"
        " ORDER BY created_at, id",
        [user_id, yesterday],
    )
    day_changes = tuple(schedule.DayChange(*row) for row in day_changes)
    query = "SELECT id, first_day, last_day FROM trip WHERE user_id = %s AND last_day >= %s ORDER BY first_day, id"
    trips = conn.execute(query, [user_id, yesterday])
    return schedule.Calendar(
        zone,
        blocks_of(conn, user_id),
        day_changes,
        tuple(schedule.Trip(*row) for row in trips),
        holidays,
        lunch_is_personal=settings.registry.value(conn, user_id, "lunch_is_personal"),
        urgent_at_lunch=settings.registry.value(conn, user_id, "urgent_at_lunch"),
    )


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
    return schedule.ItemRules(moment, needs_home, due_of(conn, user_id, item_id), confirmed_trip_id, confirmed_due)


def blocks_of(conn: psycopg.Connection, user_id: uuid.UUID) -> tuple[schedule.Block, ...]:
    """The user's blocks: sleep, work and lunch, each in the order of the week."""
    rows = conn.execute(
        "SELECT kind, weekdays, starts, ends FROM week_block WHERE user_id = %s"
        " ORDER BY array_position(%s, kind), weekdays, starts",
        [user_id, list(KINDS)],
    )
    return tuple(schedule.Block(kind, tuple(weekdays), starts, ends) for kind, weekdays, starts, ends in rows)


def due_of(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> tuple[date, date] | None:
    """The `(first_day, last_day)` of the item's `due`, or None. A clock time is the user's day of it."""
    query = "SELECT first_day, last_day, at FROM item_date WHERE user_id = %s AND item_id = %s AND role = 'due'"
    row = conn.execute(query, [user_id, item_id]).fetchone()
    return None if row is None else due_days(*row, zone_of(conn, user_id))


def due_days(
    first_day: date | None, last_day: date | None, instant: datetime | None, zone: ZoneInfo
) -> tuple[date, date] | None:
    """The `(first_day, last_day)` of a `due` row's columns, or None where there is no row."""
    if instant is not None:
        day = instant.astimezone(zone).date()
        return day, day
    return None if first_day is None else (first_day, last_day)


def zone_of(conn: psycopg.Connection, user_id: uuid.UUID) -> ZoneInfo:
    name = conn.execute("SELECT timezone FROM app_user WHERE id = %s", [user_id]).fetchone()[0]
    return ZoneInfo(name)
