"""The current occurrence of a repeating item: its dates as stored (spec-follow-up.md section 6).

The caller holds the item's lock and the user's transaction.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg

from brain import follow_up_store, pacing
from brain.calendar_store import zone_of
from brain.repeats import Repeat

# The role that repeats is the first of these the item has.
ROLES = ("due", "on", "start")


@dataclass(frozen=True)
class Occurrence:
    repeat: Repeat
    role: str
    dates: Mapping[str, pacing.Dated]  # every date of the item
    zone: ZoneInfo

    @property
    def day(self) -> date:
        """The first day of the repeating role, on the user's calendar."""
        return day_of(self.dates[self.role], self.zone)

    @property
    def slot(self) -> date:
        """The date of the series that a `date` repeat stands on, also when it was moved within it."""
        return self.repeat.slot(self.day) or self.repeat.anchor


def day_of(dated: pacing.Dated, zone: ZoneInfo) -> date:
    return dated.at.astimezone(zone).date() if dated.at else dated.first_day


def dates_of(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> dict[str, pacing.Dated]:
    query = "SELECT role, first_day, last_day, at FROM item_date WHERE user_id = %s AND item_id = %s"
    return {role: pacing.Dated(*columns) for role, *columns in conn.execute(query, [user_id, item_id])}


def occurrence_of(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> Occurrence | None:
    """None for an item that does not repeat."""
    repeat = follow_up_store.repeat_of(conn, user_id, item_id)
    if repeat is None:
        return None
    dates = dates_of(conn, user_id, item_id)
    # A repeating item always has a date: `set_repeat` gives it one, and `set_date` cannot take it.
    role = next(role for role in ROLES if role in dates)
    return Occurrence(repeat, role, dates, zone_of(conn, user_id))


def move_all(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, occurrence: Occurrence, day: date
) -> None:
    """Put the repeating role on `day`, and move the other dates by the same number of days."""
    delta = day - occurrence.day
    for role, dated in occurrence.dates.items():
        save_date(conn, user_id, item_id, role, _shifted(dated, delta, occurrence.zone))


def move_slack(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    dates: Mapping[str, pacing.Dated],
    zone: ZoneInfo,
    start: date,
    due: date,
) -> None:
    """Set both ends of a «2 o 3 días» occurrence. A clock time in `dates` stays on its new day."""
    for role, day in (("start", start), ("due", due)):
        dated = dates.get(role) or pacing.Dated(day, day)
        save_date(conn, user_id, item_id, role, _shifted(dated, day - day_of(dated, zone), zone))


def slack(repeat: Repeat) -> timedelta:
    """The time from the `start` of an occurrence to its `due`, of a repeat with `up_to`."""
    return repeat.due_after(repeat.anchor) - repeat.next_date(repeat.anchor, repeat.anchor)


def save_date(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, role: str, dated: pacing.Dated | None
) -> None:
    """Replace the date of a role. None removes it."""
    conn.execute("DELETE FROM item_date WHERE user_id = %s AND item_id = %s AND role = %s", [user_id, item_id, role])
    if dated:
        conn.execute(
            "INSERT INTO item_date (id, user_id, item_id, role, first_day, last_day, at)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [uuid.uuid4(), user_id, item_id, role, dated.first_day, dated.last_day, dated.at],
        )


def _shifted(dated: pacing.Dated, delta: timedelta, zone: ZoneInfo) -> pacing.Dated:
    if dated.at:
        # A clock time stays the same wall-clock time, also over a change of the zone's offset.
        local = dated.at.astimezone(zone)
        return pacing.Dated(at=datetime.combine(local.date() + delta, local.time(), zone))
    return pacing.Dated(dated.first_day + delta, dated.last_day + delta)
