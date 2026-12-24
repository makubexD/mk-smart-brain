"""Dates of repeating items and of alternating turns (spec-follow-up.md section 6). No database, no file and no clock.

A `date` repeat is a series counted from its anchor. A `done` repeat counts from the day it was done, so it has no
series: `slot`, `owed` and `closed_by` refuse it.
"""

from calendar import monthrange
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, timedelta

_DAYS = {"day": 1, "week": 7}
_MONTHS = {"month": 1, "year": 12}
# shortcut: a bill left unpaid for longer lists only its latest dates, so that a mistyped year cannot make a pass
# walk millions of days.
MAX_OWED = 400


def _add_months(day, months):
    """The same day of a later month, or that month's last day if it is shorter."""
    years, month = divmod(day.month - 1 + months, 12)
    year = day.year + years
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


@dataclass(frozen=True)
class Repeat:
    every: int
    unit: str  # day, week, month or year
    up_to: int | None  # «cada 2 o 3 días»: the second number, of a `done` repeat
    repeat_from: str  # date or done
    anchor: date  # the first occurrence

    def occurrence(self, n):
        """The n-th date of the series, the anchor being the 0th."""
        return self._later(self.anchor, n * self.every)

    def slot(self, day):
        """The latest series date not after `day`, or None before the anchor."""
        n = self._number(day)
        return None if n is None else self.occurrence(n)

    def after(self, day):
        """The first series date later than `day`."""
        n = self._number(day)
        return self.anchor if n is None else self.occurrence(n + 1)

    def closed_by(self, item_date, done_on, today, closed: Collection[date], money):
        """The series date a done closes. `closed` holds the dates that already have a completion.

        Money pays the oldest open date. Otherwise a done of an earlier day is of that day's date.
        """
        current = self.slot(item_date)
        if money:
            return self._open_from(current or self.anchor, closed)
        done = self.slot(done_on)
        if done_on < today and done is not None and done not in closed:
            return done
        latest = max((day for day in (done, current) if day is not None), default=self.anchor)
        return self._open_from(latest, closed)

    def next_date(self, slot, done_on, closed: Collection[date] = ()):
        """Where the item goes after closing `slot` on `done_on`. With `up_to`, this is its first day."""
        if self.repeat_from == "done":
            return self._later(done_on, self.every)
        return self._open_from(self.after(slot), closed)

    def due_after(self, done_on):
        """The last day of the next occurrence of a repeat with slack, or None."""
        return None if self.up_to is None else self._later(done_on, self.up_to)

    def owed(self, item_date, today, closed: Collection[date] = ()):
        """The open series dates from the item's own up to today."""
        day = self.slot(item_date) or self.anchor
        latest = self._number(today)
        if latest is not None:
            day = max(day, self.occurrence(max(latest - MAX_OWED, 0)))
        owed = []
        while day <= today:
            if day not in closed:
                owed.append(day)
            day = self.after(day)
        return owed

    def _open_from(self, day, closed):
        while day in closed:
            day = self.after(day)
        return day

    def _later(self, day, count):
        if self.unit in _DAYS:
            return day + timedelta(days=count * _DAYS[self.unit])
        return _add_months(day, count * _MONTHS[self.unit])

    def _number(self, day):
        """Which date of the series is the latest one not after `day`, or None."""
        if self.repeat_from != "date":
            raise ValueError("a `done` repeat has no series")
        if day < self.anchor:
            return None
        if self.unit in _DAYS:
            return (day - self.anchor).days // (self.every * _DAYS[self.unit])
        months = (day.year - self.anchor.year) * 12 + day.month - self.anchor.month
        n = months // (self.every * _MONTHS[self.unit])
        return n - 1 if self.occurrence(n) > day else n


def is_users_turn(day, turn_days, anchor):
    """The user has every even block of `turn_days` counted from `anchor`, also backwards."""
    return (day - anchor).days // turn_days % 2 == 0


def next_turn_start(day, turn_days, anchor):
    """The first day after `day` on which a turn of the user begins."""
    both = 2 * turn_days
    return day + timedelta(days=both - (day - anchor).days % both)
