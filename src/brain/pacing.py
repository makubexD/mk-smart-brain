"""When an open item reminds next (spec-follow-up.md sections 3 and 6). No database, no file and no clock."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

from brain.repeats import Repeat, is_users_turn, next_turn_start
from brain.schedule import Calendar, ItemRules

# How many of the user's turns are tried before there is no instant.
_TURNS = 60


@dataclass(frozen=True)
class Dated:
    """One date of an item: two days, or a clock time."""

    first_day: date | None = None
    last_day: date | None = None
    at: datetime | None = None


@dataclass(frozen=True)
class Attempt:
    scheduled_for: datetime
    fired_at: datetime
    kind: str


@dataclass(frozen=True)
class Facts:
    """What the pacing rules need of one item."""

    created_at: datetime
    state: str = "open"
    urgent: bool = False
    dates: Mapping[str, Dated] = field(default_factory=dict)  # by role: start, due, on
    money: str | None = None  # the direction of its money
    pace_every: int | None = None
    pace_unit: str | None = None  # hour or day
    on_ignore: str = "ask"
    paused_until: datetime | None = None
    last_response_at: datetime | None = None
    repeat: Repeat | None = None
    turn_days: int | None = None
    turn_anchor: date | None = None
    waits_since: datetime | None = None  # set while the item waits for another
    awaited_done_at: datetime | None = None  # the latest live completion of the awaited item
    done_at: datetime | None = None  # the latest live completion of this one
    rules: ItemRules = ItemRules()
    attempts: tuple[Attempt, ...] = ()
    delivered: tuple[datetime, ...] = ()


@dataclass(frozen=True)
class Settings:
    due_lead_days: int = 3
    undated_every_days: int = 7


@dataclass(frozen=True)
class Fire:
    at: datetime  # in UTC; a past instant is due now
    kind: str  # reminder or turn
    urgent: bool


def next_fire(facts: Facts, calendar: Calendar, settings: Settings, now: datetime) -> Fire | None:
    """The next message of the item, or None if nothing is to be sent."""
    if facts.state != "open" or (facts.money in ("held", "advance") and not facts.dates):
        return None
    return _Pacing(facts, calendar, settings, now).next()


class _Pacing:
    def __init__(self, facts, calendar, settings, now):
        self.facts, self.calendar, self.settings, self.now = facts, calendar, settings, now
        self.last = max(facts.attempts, key=lambda attempt: attempt.fired_at, default=None)

    def next(self):
        begin, clock = self._start()
        waiting = self._is_waiting()
        if waiting:
            due = self.facts.dates.get("due")
            if not due:
                return None
            # A deadline is not hidden by a wait.
            window = self._midnight(self._day_of(due) - timedelta(days=self.settings.due_lead_days))
            begin = max(begin, window)
            if clock and clock < window:
                clock = None
        elif self.facts.waits_since:
            begin = max(begin, self.facts.awaited_done_at)

        paused = self.facts.paused_until
        if paused and paused >= begin and not any(a.fired_at >= paused for a in self.facts.attempts):
            return self._fire(self._settle(paused))

        at = self._settle(self._candidate(begin))
        # The clock time the user gave is one message of its own, whatever the moment and the turn.
        if clock and not any(a.fired_at >= clock for a in self.facts.attempts) and (at is None or at >= clock):
            return self._fire(self._settle(clock, clock), "reminder")
        return self._fire(at)

    def _start(self):
        """(the instant reminding starts at, the clock time to send a message at), from the dates."""
        dates, created = self.facts.dates, self.facts.created_at
        for role in ("start", "on"):
            if role in dates and dates[role].at:
                return dates[role].at, dates[role].at
        clock = dates["due"].at if "due" in dates else None
        for role in ("start", "on", "due"):
            if role in dates:
                day = self._day_of(dates[role])
                if role == "due":
                    day -= timedelta(days=self.settings.due_lead_days)
                # Nothing was due before the item existed.
                return max(self._midnight(day), created), clock
        if self.facts.urgent or self.facts.pace_every or self.facts.turn_days:
            return created, None
        return self._midnight(self._local_day(created) + timedelta(days=self.settings.undated_every_days)), None

    def _is_waiting(self):
        since = self.facts.waits_since
        if not since:
            return False
        done = self.facts.awaited_done_at
        return not done or done <= max(since, self.facts.done_at or since)

    def _candidate(self, begin):
        """The earliest instant the pace allows, before the rules of moments and turns."""
        paced = self._paced()
        if not self.facts.turn_days:
            return max(begin, paced) if self.last else begin
        if not self.last:
            today = self._local_day(self.now)
            if self._is_mine(today):
                return max(begin, self._midnight(self._turn_start(today)))
            return max(begin, self._midnight(self._next_turn(today)))
        # Each turn begins with its message, whatever the pace.
        upcoming = self._midnight(self._next_turn(self._local_day(self.last.fired_at)))
        has_pace = self.facts.pace_every or self.facts.repeat
        return max(begin, min(paced, upcoming) if has_pace else upcoming)

    def _paced(self):
        """The instant after the last message that the pace gives."""
        if not self.last:
            return None
        every, unit = self.facts.pace_every, self.facts.pace_unit
        if unit == "hour":
            step = timedelta(hours=every)
            scheduled = self.last.scheduled_for.astimezone(UTC)
            # The first of the series after it went, so an outage is not followed by a burst.
            return scheduled + step * max((self.last.fired_at - scheduled) // step + 1, 1)
        if not every:
            undated = not self.facts.dates and not self.facts.urgent
            every = self.settings.undated_every_days if undated else 1
        return self._midnight(self._local_day(self.last.fired_at) + timedelta(days=every))

    def _settle(self, instant, clock=None):
        """The first instant from `instant` at which it can be sent. A past one that can go now stays as it is."""
        at = self._search(instant, clock)
        if at and at < self.now and not self._can_go(self.now, clock):
            return self._search(self.now, None)
        return at

    def _search(self, instant, clock):
        facts = self.facts
        for _ in range(_TURNS):
            at = self.calendar.next_allowed(facts.rules, instant, facts.urgent, clock)
            if not at or clock or not facts.turn_days or self._is_mine(self._local_day(at)):
                return at
            instant = self._midnight(self._next_turn(self._local_day(at)))
        return None

    def _can_go(self, instant, clock):
        if not self.calendar.is_allowed(self.facts.rules, instant, self.facts.urgent, clock):
            return False
        return bool(clock) or not self.facts.turn_days or self._is_mine(self._local_day(instant))

    def _fire(self, at, kind=None):
        if not at:
            return None
        if not kind:
            kind = "reminder"
            if self.facts.turn_days:
                start = self._turn_start(self._local_day(at))
                if not any(self._local_day(a.fired_at) >= start for a in self.facts.attempts):
                    kind = "turn"
        return Fire(at.astimezone(UTC), kind, self.facts.urgent)

    def _is_mine(self, day):
        return is_users_turn(day, self.facts.turn_days, self.facts.turn_anchor)

    def _next_turn(self, day):
        return next_turn_start(day, self.facts.turn_days, self.facts.turn_anchor)

    def _turn_start(self, day):
        """The first day of the turn that `day` is in."""
        return day - timedelta(days=(day - self.facts.turn_anchor).days % self.facts.turn_days)

    def _day_of(self, dated):
        return self._local_day(dated.at) if dated.at else dated.first_day

    def _local_day(self, instant):
        return instant.astimezone(self.calendar.zone).date()

    def _midnight(self, day):
        return datetime.combine(day, time(0), self.calendar.zone).astimezone(UTC)
