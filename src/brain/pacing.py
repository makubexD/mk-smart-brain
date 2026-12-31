"""When an open item reminds next (spec-follow-up.md sections 3, 4 and 6). No database, no file and no clock."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from brain.repeats import Repeat, is_users_turn, next_turn_start
from brain.schedule import Calendar, ItemRules

# How many of the user's turns are tried before there is no instant.
_TURNS = 60
# The most firings `skipped` looks at, and the most occurrences searched for a clock time.
_MAX_SKIPPED = 1000


@dataclass(frozen=True)
class Dated:
    """One date of an item: two days, or a clock time."""

    first_day: date | None = None
    last_day: date | None = None
    at: datetime | None = None


def day_of(dated: Dated, zone: ZoneInfo) -> date:
    """The first day of a date, on the calendar of `zone`."""
    return dated.at.astimezone(zone).date() if dated.at else dated.first_day


@dataclass(frozen=True)
class Attempt:
    scheduled_for: datetime
    fired_at: datetime
    kind: str  # reminder, turn or ask
    delivered_at: datetime | None = None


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
    paused_exact: bool = False  # «1 hora»: the pause is a clock time
    last_response_at: datetime | None = None
    repeat: Repeat | None = None
    turn_days: int | None = None
    turn_anchor: date | None = None
    waits_since: datetime | None = None  # set while the item waits for another
    awaited_closed: bool = False  # the awaited item is done for good: the wait is over
    awaited_done_at: datetime | None = None  # the latest live completion of the awaited item
    done_at: datetime | None = None  # the latest live completion of this one
    rules: ItemRules = ItemRules()
    attempts: tuple[Attempt, ...] = ()
    closed: frozenset[date] = frozenset()  # the series dates of the repeat that are done


@dataclass(frozen=True)
class Settings:
    due_lead_days: int = 3
    undated_every_days: int = 7
    ask_after_days: int = 8
    ask_again_days: int = 7
    escalate_after_days: int = 3
    escalate_every_hours: int = 3
    quiet_after_save_minutes: int = 60


@dataclass(frozen=True)
class Fire:
    at: datetime  # in UTC; a past instant is due now
    kind: str  # reminder, turn or ask
    urgent: bool


def next_fire(facts: Facts, calendar: Calendar, settings: Settings, now: datetime) -> Fire | None:
    """The next message of the item, or None if nothing is to be sent."""
    if is_silent(facts):
        return None
    return _Pacing(facts, calendar, settings, now).next()


def next_after(
    facts: Facts, calendar: Calendar, settings: Settings, now: datetime, scheduled_for: datetime, kind: str
) -> datetime | None:
    """The next instant once `scheduled_for` has its attempt: the earlier of the message being delivered and not."""
    # An instant still to come counts as fired then, so that the pace moves past it.
    fired_at = max(now, scheduled_for)
    found = []
    for delivered_at in (fired_at, None):
        attempts = (*facts.attempts, Attempt(scheduled_for, fired_at, kind, delivered_at))
        fire = next_fire(replace(facts, attempts=attempts), calendar, settings, now)
        if fire:
            found.append(fire.at)
    return min(found, default=None)


def is_mine(facts: Facts, day: date) -> bool:
    """Whether `day` is the user's to be told: always, unless they take turns."""
    return not facts.turn_days or is_users_turn(day, facts.turn_days, facts.turn_anchor)


def is_urgent(facts: Facts, calendar: Calendar, settings: Settings, instant: datetime) -> bool:
    """Whether a message at `instant` counts as urgent: the item is, or ignoring it has escalated."""
    pacing = _Pacing(facts, calendar, settings, instant)
    pacing._enter_stage(pacing._local_day(instant))
    return pacing.urgent


def is_wait_far_off(facts: Facts, calendar: Calendar, settings: Settings, now: datetime) -> bool:
    """Whether a waiting item's deadline is still too far to be told in spite of the wait."""
    if not _is_waiting(facts) or "due" not in facts.dates:
        return False
    pacing = _Pacing(facts, calendar, settings, now)
    return now < pacing._wait_window()


def is_silent(facts: Facts) -> bool:
    """Whether nothing is to be sent by design, whatever the calendar says."""
    if facts.state != "open" or (facts.money in ("held", "advance") and not facts.dates):
        return True
    return _is_waiting(facts) and "due" not in facts.dates


def _is_waiting(facts: Facts) -> bool:
    since, done = facts.waits_since, facts.awaited_done_at
    return bool(since) and not facts.awaited_closed and (not done or done <= max(since, facts.done_at or since))


def skipped(facts: Facts, calendar: Calendar, settings: Settings, scheduled_for: datetime, now: datetime) -> int:
    """How many firings of the pace were missed after `scheduled_for`, up to `_MAX_SKIPPED`."""
    return _Pacing(facts, calendar, settings, now).skipped(scheduled_for)


class _Pacing:
    def __init__(self, facts, calendar, settings, now):
        self.facts, self.calendar, self.settings, self.now = facts, calendar, settings, now
        self.last = max(facts.attempts, key=lambda attempt: attempt.fired_at, default=None)
        self.asked_on = self._asked_on()
        # What ignoring the item has led to; `_enter_stage` sets both for the day of a message.
        self.stage, self.urgent = "paced", facts.urgent

    def next(self):
        begin, clock, unquieted = self._start()
        repeats = bool(clock and self.facts.repeat and self.facts.repeat.repeat_from == "date")
        window = None
        waiting = _is_waiting(self.facts)
        if waiting:
            # A deadline is not hidden by a wait.
            window = self._wait_window()
            begin, unquieted = max(begin, window), max(unquieted, window)
            if clock and clock < window and not repeats:
                clock = None
        elif self.facts.waits_since:
            # With no date, only the wait held it: the start of an undated item does not count.
            done = self.facts.awaited_done_at
            if self.facts.dates:
                begin, unquieted = max(begin, done), max(unquieted, done)
            else:
                begin = unquieted = done

        self.starts_at = begin
        paused = self.facts.paused_until
        if paused and paused >= unquieted and not any(a.fired_at >= paused for a in self.facts.attempts):
            # Only a trip holds an exact pause back; then it waits for an allowed time and turn like any other.
            exact = self.facts.paused_exact and self.calendar.is_allowed(self.facts.rules, paused, self.urgent, paused)
            if exact:
                at = self._settle(paused, paused)
                # In the other person's turn it is no «turn» message; in the user's own it may be the first one.
                return self._fire(at, "reminder" if at and not self._is_mine(self._local_day(at)) else None)
            return self._fire(self._settle(paused))

        today = self._local_day(self.now)
        at, kind = self._ordinary(begin, today)
        if at and self._local_day(at) > today:
            # By a later day, today's message is one more ignored day.
            tomorrow = today + timedelta(days=1)
            at, kind = self._ordinary(max(begin, self._midnight(tomorrow)), tomorrow)
        if repeats:
            return self._fire_repeat(clock, window, at, kind)
        # The clock time the user gave is one message of its own, whatever the moment and the turn.
        if clock and not any(a.fired_at >= clock for a in self.facts.attempts) and (at is None or at >= clock):
            return self._fire(self._settle(clock, clock), "reminder")
        return self._fire(at, kind)

    def _wait_window(self) -> datetime:
        """When a waiting item's deadline comes near enough to be told."""
        due_day = self._day_of(self.facts.dates["due"])
        return self._midnight(due_day - timedelta(days=self.settings.due_lead_days))

    def _fire_repeat(
        self, clock: datetime, window: datetime | None, at: datetime | None, kind: str | None
    ) -> Fire | None:
        """The clock time of a `date` repeat is the day's message of each occurrence, else the paced one goes."""
        occurrence = self._occurrence_clock(clock, window)
        if not occurrence or (at and self._local_day(at) < self._local_day(occurrence)):
            # Looking for the clock time left the stage of another day.
            if at:
                self._enter_stage(self._local_day(at))
            return self._fire(at, kind)
        self._enter_stage(self._local_day(occurrence))
        settled = self._settle(occurrence, occurrence)
        if not settled:
            return None
        self._enter_stage(self._local_day(settled))
        question = self._question(self._local_day(settled))
        return self._fire(settled, "ask" if question == "ask" else None)

    def _occurrence_clock(self, clock: datetime, window: datetime | None) -> datetime | None:
        """The clock time to send next: of the latest arrived open occurrence, else of the next one.

        It keeps its distance in days from the repeating role's date. It is in the user's turns only, and not on a day
        that had its message since the last response. None if there is none within `_MAX_SKIPPED`.
        """
        repeat, dates = self.facts.repeat, self.facts.dates
        local = clock.astimezone(self.calendar.zone)
        role_day = next(self._day_of(dates[role]) for role in ("due", "on", "start") if role in dates)
        offset = local.date() - role_day
        own = repeat.slot(role_day) or repeat.anchor
        if own != role_day and own in self.facts.closed:
            own = repeat.after(own)  # the item stands on the next one, moved earlier
        arrived = repeat.slot(self._local_day(self.now) - offset)
        slot = max(own, arrived) if arrived else own
        since = self.facts.last_response_at
        # An hourly item has many messages a day, and its clock time holds back the earlier ones.
        counted = () if self.facts.pace_unit == "hour" else self.facts.attempts
        told = {self._local_day(a.fired_at) for a in counted if not since or a.fired_at > since}
        for _ in range(_MAX_SKIPPED):
            instant = clock if slot == own else datetime.combine(slot + offset, local.time(), self.calendar.zone)
            day = self._local_day(instant)
            self._enter_stage(day)
            gone = slot in self.facts.closed or day in told or any(a.fired_at >= instant for a in self.facts.attempts)
            off_turn = self.facts.turn_days and not self._is_mine(day)
            if not (gone or off_turn or (window and instant < window) or self._question(day) == "quiet"):
                return instant
            slot = repeat.after(slot)
        return None

    def skipped(self, scheduled_for):
        self._enter_stage(self._local_day(scheduled_for))
        step, in_hours = self._step()
        if not step:
            return 0
        count = 0
        local = scheduled_for.astimezone(self.calendar.zone)
        for number in range(1, _MAX_SKIPPED + 1):
            if in_hours:
                at = scheduled_for.astimezone(UTC) + step * number
            else:
                # The same wall-clock time, also over a change of the zone's offset.
                at = datetime.combine(local.date() + step * number, local.time(), self.calendar.zone)
            if at > self.now:
                break
            count += self._can_go(at, None)
        return count

    def _ordinary(self, begin, day):
        """(the instant, the kind if it is not the usual one) of the message that the pace gives, for `day`."""
        self._enter_stage(day)
        at = self._settle(self._candidate(begin))
        return at, "ask" if at and self._question(self._local_day(at)) == "ask" else None

    def _question(self, day: date) -> str | None:
        """What the question makes of a message on `day`: "ask", "quiet" for none between two, or None."""
        if self.stage == "ask":
            return "ask"
        if self.stage != "asked" or self._is_near_due(day):
            return None
        return "quiet" if day < self._ask_again_on() else "ask"

    def _enter_stage(self, day):
        """What has happened by `day` for want of a response: paced, daily, escalate, ask or asked."""
        on_ignore = self.facts.on_ignore
        ignored = self._ignored_days(day)
        if on_ignore == "never":
            stage = "paced"
        elif self.asked_on:
            stage = "asked"
        elif ignored >= self.settings.ask_after_days - 1:
            stage = "ask"
        elif on_ignore == "escalate":
            stage = "escalate" if ignored >= self.settings.escalate_after_days - 1 else "paced"
        else:
            stage = "daily" if ignored else "paced"
        self.stage, self.day = stage, day
        self.urgent = self.facts.urgent or stage == "escalate"

    def _unanswered(self):
        """The delivered messages since the last response that ask for one."""
        since = self.facts.last_response_at
        for attempt in self.facts.attempts:
            delivered = attempt.delivered_at
            if delivered and attempt.kind != "turn" and (not since or delivered > since):
                yield attempt

    def _ignored_days(self, day):
        delivered = {self._local_day(attempt.delivered_at) for attempt in self._unanswered()}
        return sum(1 for earlier in delivered if earlier < day)

    def _asked_on(self):
        asked = (self._local_day(a.delivered_at) for a in self._unanswered() if a.kind == "ask")
        return max(asked, default=None)

    def _ask_again_on(self):
        return self.asked_on + timedelta(days=self.settings.ask_again_days)

    def _due_days(self):
        """The days that count as a deadline: the `due`, or every open date of a repeating bill and the next."""
        facts = self.facts
        if facts.money and facts.repeat:
            dated = next((facts.dates[role] for role in ("due", "on", "start") if role in facts.dates), None)
            if not dated:
                return []
            today = self._local_day(self.now)
            following = facts.repeat.after(today)
            while following in facts.closed:
                following = facts.repeat.after(following)
            item_day = self._day_of(dated)
            # The occurrence the item stands on is due on its own date, also when moved off the series.
            stands_on = facts.repeat.slot(item_day) or facts.repeat.anchor
            days = [*facts.repeat.owed(item_day, today, facts.closed), following]
            return [item_day if day == stands_on else day for day in days]
        due = facts.dates.get("due")
        return [self._day_of(due)] if due else []

    def _is_near_due(self, day):
        lead = timedelta(days=self.settings.due_lead_days)
        return any(due - lead <= day <= due for due in self._due_days())

    def _start(self):
        """(the instant reminding starts at, the clock time to send a message at, the start without the quiet).

        A new item is quiet for a while, unless it is urgent. A said time and a snooze do not wait for that.
        """
        dates, created = self.facts.dates, self.facts.created_at
        quiet = 0 if self.facts.urgent else self.settings.quiet_after_save_minutes
        earliest = created + timedelta(minutes=quiet)
        for role in ("start", "on"):
            if role in dates and dates[role].at:
                return dates[role].at, dates[role].at, dates[role].at
        clock = dates["due"].at if "due" in dates else None
        for role in ("start", "on", "due"):
            if role in dates:
                day = self._day_of(dates[role])
                if role == "due":
                    day -= timedelta(days=self.settings.due_lead_days)
                # Nothing was due before the item existed.
                midnight = self._midnight(day)
                return max(midnight, earliest), clock, max(midnight, created)
        if self.facts.urgent or self.facts.pace_every or self.facts.turn_days:
            return earliest, None, created
        first = self._midnight(self._local_day(created) + timedelta(days=self.settings.undated_every_days))
        return max(first, earliest), None, first

    def _candidate(self, begin):
        """`_after_last`, but never earlier than an answer given since the last message: it would be called late."""
        at = self._after_last(begin)
        since = self.facts.last_response_at
        if since and (not self.last or since > self.last.fired_at):
            return max(at, since)
        return at

    def _was_moved_later(self):
        """Whether an answer moved the start past the day of the last message: its pace does not hold the item back."""
        since = self.facts.last_response_at
        if not self.last or not since or since <= self.last.fired_at:
            return False
        return self._local_day(self.starts_at) > self._local_day(self.last.fired_at)

    def _was_released(self):
        """Whether an undated item's wait ended with no message since it began: the earlier pace does not hold it."""
        since = self.facts.waits_since
        if self.facts.dates or not since or not self.last or _is_waiting(self.facts):
            return False
        return self.last.fired_at <= since

    def _after_last(self, begin):
        """The earliest instant the pace allows, before the rules of moments and turns."""
        if self._was_moved_later() or self._was_released():
            return begin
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
        """The instant after the last message that the pace of the stage gives."""
        if not self.last:
            return None
        if self.stage == "asked":
            return self._after_question()
        step, in_hours = self._step()
        if in_hours:
            scheduled = self.last.scheduled_for.astimezone(UTC)
            # The first of the series after it went, so an outage is not followed by a burst.
            following = scheduled + step * max((self.last.fired_at - scheduled) // step + 1, 1)
            return max(following, self._escalation_start()) if self.stage == "escalate" else following
        return self._midnight(self._local_day(self.last.fired_at) + (step or timedelta(days=1)))

    def _escalation_start(self):
        """The midnight that escalation began at: no message of it is scheduled for earlier, where it would be late."""
        needed = self.settings.escalate_after_days - 1
        if not needed:
            return self.facts.created_at
        days = sorted({self._local_day(attempt.delivered_at) for attempt in self._unanswered()})
        return self._midnight(days[needed - 1] + timedelta(days=1))

    def _step(self):
        """(the time between two messages in this stage, whether it counts in hours).

        None for a turn item with only its `turn` message.
        """
        facts = self.facts
        if self.stage == "escalate":
            return timedelta(hours=self.settings.escalate_every_hours), True
        if self.stage == "asked":
            return timedelta(days=self.settings.ask_again_days), False
        in_hours = facts.pace_unit == "hour"
        if in_hours:
            step = timedelta(hours=facts.pace_every)
        elif facts.pace_every:
            step = timedelta(days=facts.pace_every)
        elif facts.turn_days and not facts.repeat:
            return None, False
        else:
            undated = not facts.dates and not facts.urgent
            step = timedelta(days=self.settings.undated_every_days if undated else 1)
        # Ignored, nothing comes more than once a day.
        if self.stage in ("daily", "ask") and step < timedelta(days=1):
            return timedelta(days=1), False
        return step, in_hours

    def _after_question(self):
        """A week after the question, but daily from `due_lead_days` before a deadline."""
        next_day = self._local_day(self.last.fired_at) + timedelta(days=1)
        first = max(next_day, self._ask_again_on())
        lead = timedelta(days=self.settings.due_lead_days)
        for due in self._due_days():
            nearby = max(next_day, due - lead, self.day)
            if nearby <= due:
                first = min(first, nearby)
        return self._midnight(first)

    def _settle(self, instant, clock=None):
        """The first instant from `instant` at which it can be sent. A past one that can go now stays as it is."""
        at = self._search(instant, clock)
        if at and at < self.now and not self._can_go(self.now, clock):
            return self._search(self.now, None)
        return at

    def _search(self, instant, clock):
        facts = self.facts
        for _ in range(_TURNS):
            at = self.calendar.next_allowed(facts.rules, instant, self.urgent, clock)
            if not at or clock or not facts.turn_days or self._is_mine(self._local_day(at)):
                return at
            instant = self._midnight(self._next_turn(self._local_day(at)))
        return None

    def _can_go(self, instant, clock):
        if not self.calendar.is_allowed(self.facts.rules, instant, self.urgent, clock):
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
        return Fire(at.astimezone(UTC), kind, self.urgent)

    def _is_mine(self, day):
        return is_mine(self.facts, day)

    def _next_turn(self, day):
        return next_turn_start(day, self.facts.turn_days, self.facts.turn_anchor)

    def _turn_start(self, day):
        """The first day of the turn that `day` is in."""
        return day - timedelta(days=(day - self.facts.turn_anchor).days % self.facts.turn_days)

    def _day_of(self, dated):
        return day_of(dated, self.calendar.zone)

    def _local_day(self, instant):
        return instant.astimezone(self.calendar.zone).date()

    def _midnight(self, day):
        return datetime.combine(day, time(0), self.calendar.zone).astimezone(UTC)
