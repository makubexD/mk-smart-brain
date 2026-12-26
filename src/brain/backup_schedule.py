"""When a backup is due and which copies stay. No I/O; every instant is given by the caller."""

import re
from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from brain import settings

# The module of the two settings; `/ajustes` leaves it out.
MODULE = "operations"

FREQUENCIES = ("every_6h", "daily", "weekly", "monthly", "never")
FREQUENCY_KEY, TIME_KEY = "backup_frequency", "backup_time"

_NAME = re.compile(r"brain-(\d{8}T\d{6}Z)\.dump\.age")
_STAMP = "%Y%m%dT%H%M%SZ"
# Further back than the longest month, so a monthly slot is always among the days looked at.
_DAYS_BACK = 32

settings.registry.declare(settings.Setting(FREQUENCY_KEY, "str", "daily", MODULE, lambda value: value in FREQUENCIES))
settings.registry.declare(settings.Setting(TIME_KEY, "time", time(3, 0), MODULE))


def latest_slot(frequency: str, at: time, zone: ZoneInfo, now: datetime) -> datetime | None:
    """The last scheduled instant at or before `now`, in UTC; None for `never`."""
    if frequency == "never":
        return None
    hours = [at]
    if frequency == "every_6h":
        hours = [at.replace(hour=(at.hour + step) % 24) for step in range(0, 24, 6)]
    today = now.astimezone(zone).date()
    days = (today - timedelta(days=back) for back in range(_DAYS_BACK + 1))
    slots = (
        datetime.combine(day, hour, zone).astimezone(UTC) for day in days if _runs_on(frequency, day) for hour in hours
    )
    return max(slot for slot in slots if slot <= now)


def _runs_on(frequency: str, day: date) -> bool:
    if frequency == "weekly":
        return day.weekday() == 0
    if frequency == "monthly":
        return day.day == 1
    return True


def is_outstanding(slot: datetime | None, ok_at: datetime | None, now: datetime) -> bool:
    """Whether the run of `slot` still has no good backup. One stamped later than `now` does not count."""
    if slot is None:
        return False
    return ok_at is None or not slot <= ok_at <= now


def is_due(
    slot: datetime | None, ok_at: datetime | None, tried_at: datetime | None, now: datetime, retry: timedelta
) -> bool:
    """Whether to run now: outstanding, and not tried within `retry`."""
    if not is_outstanding(slot, ok_at, now):
        return False
    return tried_at is None or tried_at < slot or tried_at > now or now - tried_at >= retry


def name_for(now: datetime) -> str:
    return f"brain-{now.astimezone(UTC).strftime(_STAMP)}.dump.age"


def instant_of(name: str) -> datetime | None:
    """The instant a copy was made, by its name; None for any other name."""
    found = _NAME.fullmatch(name)
    if found is None:
        return None
    try:
        return datetime.strptime(found[1], _STAMP).replace(tzinfo=UTC)
    except ValueError:
        return None


def to_remove(names: Iterable[str], now: datetime, keep_all_days: float, keep_daily_days: float) -> set[str]:
    """The copies to delete. All younger than `keep_all_days` stay, then the newest of each UTC day up to
    `keep_daily_days`; the newest of all always stays. A name that is no copy is never returned.
    """
    copies = sorted(((made, name) for name in names if (made := instant_of(name))), reverse=True)
    days: set[date] = set()
    removed = set()
    for place, (made, name) in enumerate(copies):
        age = now - made
        newest_of_its_day = made.date() not in days
        days.add(made.date())
        stays = age < timedelta(days=keep_all_days) or (newest_of_its_day and age <= timedelta(days=keep_daily_days))
        if place and not stays:
            removed.add(name)
    return removed
