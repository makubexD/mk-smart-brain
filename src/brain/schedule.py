"""When the user can be reminded (spec-availability.md). No database, no file and no clock.

A block is `[starts, ends)` in wall-clock time and belongs to the day it starts. `ends` before `starts` means the
next day. Weekdays are ISO, 1 (Monday) to 7.
"""

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from brain.clock import require_aware


@dataclass(frozen=True)
class Block:
    kind: str
    weekdays: tuple[int, ...]
    starts: time
    ends: time


@dataclass(frozen=True)
class DayChange:
    kind: str
    first_day: date
    last_day: date
    created_at: datetime
    id: UUID


@dataclass(frozen=True)
class Trip:
    id: UUID
    first_day: date
    last_day: date


@dataclass(frozen=True)
class ItemRules:
    """What the rules need of an item. `due` is `(first_day, last_day)`; `confirmed_due` is a due's last day."""

    moment: str | None = None
    needs_home: bool | None = None
    due: tuple[date, date] | None = None
    confirmed_trip_id: UUID | None = None
    confirmed_due: date | None = None


def pauses(trip: Trip, item: ItemRules) -> bool:
    """An item with a `due` pauses only with a confirmed tap for this trip and this due day."""
    if item.needs_home is not True:
        return False
    return item.due is None or (item.confirmed_trip_id == trip.id and item.confirmed_due == item.due[1])


# How late a clock time still counts.
CLOCK_GRACE = timedelta(hours=1)

# How far ahead the next instant is looked for.
SEARCH = timedelta(days=366)
# Searched first: almost every answer is this close, and a shorter search is much cheaper.
NEAR = timedelta(days=8)


PRESET = (
    Block("sleep", (1, 2, 3, 4, 5, 6, 7), time(22), time(9)),
    Block("work", (1, 2, 3, 4, 5), time(9), time(18)),
    Block("lunch", (1, 2, 3, 4, 5), time(13), time(14)),
)


@dataclass(frozen=True)
class Calendar:
    zone: ZoneInfo
    blocks: tuple[Block, ...]
    day_changes: tuple[DayChange, ...]
    trips: tuple[Trip, ...]
    holidays: Mapping[date, str]
    lunch_is_personal: bool = False
    urgent_at_lunch: bool = True

    def is_working(self, day: date) -> bool:
        """The newest day change covering the day decides; with none, a work block and no holiday."""
        covering = [change for change in self.day_changes if change.first_day <= day <= change.last_day]
        if covering:
            return max(covering, key=lambda change: (change.created_at, change.id)).kind == "work"
        return bool(self._of_weekday("work", day.isoweekday())) and day not in self.holidays

    def hours(self, kind: str, day: date) -> tuple[Block, ...]:
        """The `work` or `lunch` blocks of the day's weekday, or of the nearest earlier weekday that has work."""
        for back in range(7):
            weekday = (day.isoweekday() - 1 - back) % 7 + 1
            if self._of_weekday("work", weekday):
                return self._of_weekday(kind, weekday)
        return ()

    def is_asleep(self, instant: datetime) -> bool:
        local = self._local(instant)
        return any(
            _covers(block, day, local)
            for day in _days_reaching(local)
            for block in self._of_weekday("sleep", day.isoweekday())
        )

    def is_at_work(self, instant: datetime) -> bool:
        local = self._local(instant)
        return any(
            _covers(block, day, local)
            for day in _days_reaching(local)
            if self.is_working(day)
            for block in self.hours("work", day)
        )

    def is_allowed(self, item: ItemRules, instant: datetime, urgent: bool, clock_time: datetime | None = None) -> bool:
        """May the item be reminded now. `clock_time` is for that one message: a repeat or nag passes none."""
        local = self._local(instant)
        paused = self._is_paused(item, local.date())
        if clock_time is not None:
            require_aware(clock_time)
            # In UTC: between two times of one zone, Python compares the wall clock and ignores a repeated hour.
            late = instant.astimezone(UTC) - clock_time.astimezone(UTC)
            if timedelta() <= late < CLOCK_GRACE and not self._is_paused(item, self._local(clock_time).date()):
                return not paused
        if paused or self.is_asleep(instant):
            return False

        moment = item.moment or "free"
        if moment == "any":
            return True
        if moment == "work":
            return self.is_at_work(instant)
        if moment == "office":
            return self._is_office_time(local)
        if moment != "free":
            raise ValueError(f"unknown moment: {moment}")
        if self._is_at_lunch(local):
            return self.lunch_is_personal or (urgent and self.urgent_at_lunch)
        return not self.is_at_work(instant)

    def next_allowed(
        self, item: ItemRules, instant: datetime, urgent: bool, clock_time: datetime | None = None
    ) -> datetime | None:
        """The first instant at or after `instant` that is allowed, in UTC; None if there is none within `SEARCH`.

        A clock time still to come is the answer, also when something earlier is allowed.
        """
        require_aware(instant)
        start = instant.astimezone(UTC)
        if clock_time is not None:
            require_aware(clock_time)
            asked = clock_time.astimezone(UTC)
            if asked > start:
                if not self._is_paused(item, self._local(asked).date()):
                    return asked
                start, clock_time = asked, None
        if self.is_allowed(item, start, urgent, clock_time):
            return start
        for span in (NEAR, SEARCH):
            found = next((at for at in self._changes_after(start, span) if self.is_allowed(item, at, urgent)), None)
            if found:
                return found
        return None

    def next_free(self, instant: datetime) -> datetime | None:
        """The start of the next free time after `instant`, in UTC. Trips do not move it."""
        # An item with no record: the `free` rule, which no trip pauses.
        return self._next_start(instant, lambda at: self.is_allowed(ItemRules(), at, urgent=False))

    def next_wake(self, instant: datetime) -> datetime | None:
        """The end of the next sleep after `instant`, in UTC."""
        return self._next_start(instant, lambda at: not self.is_asleep(at))

    def _next_start(self, instant: datetime, holds: Callable[[datetime], bool]) -> datetime | None:
        """The first instant after `instant` where `holds` turns true."""
        require_aware(instant)
        start = instant.astimezone(UTC)
        before = holds(start)
        for at in self._changes_after(start):
            now = holds(at)
            if now and not before:
                return at
            before = now
        return None

    def _changes_after(self, start: datetime, span: timedelta = SEARCH) -> list[datetime]:
        """The instants after `start` where the rules can change, in order.

        Those are midnight, a block's start or end, and a change of the zone's offset, which is also where a wall-clock
        time that the zone skips moves to.
        """
        end = start + span
        first = self._local(start).date() - timedelta(days=1)
        times = {time(0)} | {at for block in self.blocks for at in (block.starts, block.ends)}
        points = {
            # Both folds: a repeated time counts both times.
            datetime.combine(first + timedelta(days=number), at.replace(fold=fold), self.zone).astimezone(UTC)
            for number in range(span.days + 3)
            for at in times
            for fold in (0, 1)
        }
        points.update(_offset_changes(self.zone, start, end))
        return sorted(at for at in points if start < at <= end)

    def _is_paused(self, item: ItemRules, day: date) -> bool:
        return any(trip.first_day <= day <= trip.last_day and pauses(trip, item) for trip in self.trips)

    def _is_at_lunch(self, local: datetime) -> bool:
        return any(
            _covers(block, day, local)
            for day in _days_reaching(local)
            if self.is_working(day)
            for block in self.hours("lunch", day)
        )

    def _is_office_time(self, local: datetime) -> bool:
        """Never at a weekend or on a holiday. On a working day the lunch block, else the usual work hours."""
        if self._is_office_closed(local.date()):
            return False
        return any(
            _covers(block, day, local)
            for day in _days_reaching(local)
            # A night block belongs to the day it starts, so that day must have offices open too.
            if not self._is_office_closed(day)
            for block in (self.is_working(day) and self.hours("lunch", day)) or self.hours("work", day)
        )

    def _is_office_closed(self, day: date) -> bool:
        return day.isoweekday() > 5 or day in self.holidays

    def _of_weekday(self, kind: str, weekday: int) -> tuple[Block, ...]:
        return tuple(block for block in self.blocks if block.kind == kind and weekday in block.weekdays)

    def _local(self, instant: datetime) -> datetime:
        """The wall-clock time in the user's zone."""
        require_aware(instant)
        return instant.astimezone(self.zone).replace(tzinfo=None)


def _offset_changes(zone: ZoneInfo, start: datetime, end: datetime) -> Iterator[datetime]:
    """The first minute of each new offset of the zone, from `start` to `end`. At most one change a day is seen."""

    def offset(at: datetime) -> timedelta | None:
        return at.astimezone(zone).utcoffset()

    minute = timedelta(minutes=1)
    day_start = start.replace(second=0, microsecond=0)
    while day_start < end:
        low, high = day_start, day_start + timedelta(days=1)
        if offset(low) != offset(high):
            while high - low > minute:
                middle = low + (high - low) // minute // 2 * minute
                low, high = (middle, high) if offset(middle) == offset(low) else (low, middle)
            yield high
        day_start += timedelta(days=1)


def _days_reaching(local: datetime) -> tuple[date, date]:
    """The days whose blocks can cover this wall-clock time: its own and the one before."""
    return local.date(), local.date() - timedelta(days=1)


def _covers(block: Block, day: date, local: datetime) -> bool:
    ends_on = day if block.starts < block.ends else day + timedelta(days=1)
    return datetime.combine(day, block.starts) <= local < datetime.combine(ends_on, block.ends)
