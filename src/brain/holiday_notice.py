"""Telling the owner that a year has no national holidays listed (spec-availability.md section 3)."""

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta

import psycopg

from brain import layout, lost_updates, run_state, schedule
from brain.bot_api import BotApi
from brain.holidays import missing_years

# In the state file of `bot`.
_TOLD, _NOT_BEFORE = "holidays_told", "holidays_not_before"


def send(
    record: run_state.Recorder,
    conn: psycopg.Connection,
    api: BotApi,
    now: datetime,
    holidays: Mapping[date, str],
    timeout: float,
) -> None:
    """Tell the owner of the years with no holidays, once for each, when they are awake."""
    told = _told(record)
    # The owner's day is one of these three, whatever their zone: with nothing new, the database is not asked.
    today = now.astimezone(UTC).date()
    if all(set(missing_years(holidays, today + timedelta(days=shift))) <= told for shift in (-1, 0, 1)):
        return
    named: list[int] = []

    def text_for(calendar: schedule.Calendar) -> str | None:
        missing = missing_years(holidays, now.astimezone(calendar.zone).date())
        if calendar.is_asleep(now) or set(missing) <= told:
            return None
        named.extend(missing)
        return _text(missing)

    if lost_updates.tell_owner(record, conn, api, now, holidays, timeout, _NOT_BEFORE, "missing holidays", text_for):
        record.update(**{_TOLD: sorted(told | set(named)), _NOT_BEFORE: None})


def _told(record: run_state.Recorder) -> set[int]:
    """The years already told. A value of another shape counts as none."""
    years = record.get(_TOLD)
    if not isinstance(years, list) or not all(isinstance(year, int) for year in years):
        return set()
    return set(years)


def _text(years: list[int]) -> str:
    """For one year, or this one and the next."""
    named = str(years[0]) if len(years) == 1 else layout.say("holidays_two", first=years[0], second=years[1])
    return layout.say("holidays_missing", years=named)
