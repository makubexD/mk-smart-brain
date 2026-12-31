"""The days, ranges and clock times a message names (spec section 3). The words are in rules/es.toml."""

import re
import unicodedata
from calendar import monthrange
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from brain import words

# A year or a count beyond these is not read: the words stay in the title.
YEARS = range(2000, 2101)
_MOST_UNITS = 1000
# A day number, not the start of a longer number, a decimal, a clock time, «15/03» or a percentage.
_DAY_OF_MONTH = r"(?:3[01]|[12]\d|0?[1-9])"
_NOT_LONGER = r"(?![.,:/-]?\d)(?! ?%)"
# Where a month or a range says the number is a day, «32» is one too: it is refused whole, not read in half.
_NAMED_DAY_NUMBER = r"\d{1,2}" + _NOT_LONGER
_MONTH_NUMBER = r"(?:1[0-2]|0?[1-9])"
# «1°» is no day of the month unless the month follows.
_NO_ORDINAL = r"(?![°º])"
# «el N» alone: only 1 to 31, so that «tomar el 45» is left as words.
_DAY = _DAY_OF_MONTH + _NOT_LONGER + _NO_ORDINAL
# shortcut: only plurals in -as and -os make «a las 3 hermanas» a count; «a las 3 mujeres» is still a time.
# The verbs of «salimos» and «vamos» are no plural.
_PLURAL = re.compile(r" (?!\w*[aei]mos(?!\w))\w{3,}[ao]s(?!\w)")
# Months to look through for one that has the day, and years for 29 February.
_MONTHS_AHEAD = 48
_YEARS_AHEAD = 8
# The most characters role words take before a date; looking no further keeps a long message quick.
_ROLE_REACH = 60


@dataclass(frozen=True)
class Day:
    """A day, or a range of days, and where its words are in the text.

    With a clock time, `at` is the instant, `time` where its words are, and `other` the instant for the
    other half of the day, when none was said.
    """

    first: date
    last: date
    start: int
    end: int
    at: datetime | None = None
    other: datetime | None = None
    time: tuple[int, int] | None = None


@dataclass(frozen=True)
class _Time:
    """The hours a clock time may mean, two when no period word says which, and where its words are."""

    hours: tuple[int, ...]
    minute: int
    start: int
    end: int


def _date(year, month, day):
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _next_day_of_month(day, start):
    year, month = start.year, start.month
    for _ in range(_MONTHS_AHEAD):
        found = _date(year, month, day)
        if found and found >= start:
            return found
        year, month = (year, month + 1) if month < 12 else (year + 1, 1)
    return None


def _next_date(day, month, today):
    for year in range(today.year, today.year + _YEARS_AHEAD + 1):
        found = _date(year, month, day)
        if found and found >= today:
            return found
    return None


def _named_date(day, month, year, today):
    if year is None:
        return _next_date(day, month, today)
    return _date(int(year), month, day) if int(year) in YEARS else None


def _part_of_month(first, last, month, year, today):
    """Days first to last of the month, `last` cut to the month's end. No year: the next that is not over."""

    def within(of_year):
        end = min(last, monthrange(of_year, month)[1])
        return date(of_year, month, first), date(of_year, month, end)

    if year is not None:
        return within(int(year)) if int(year) in YEARS else None
    found = within(today.year)
    return found if found[1] >= today else within(today.year + 1)


def _single(day):
    return (day, day) if day else None


def _no_day(match: re.Match[str]) -> None:
    """For words that name no day at all, so nothing was refused."""
    return


def _rules(spanish, today):
    """(pattern, reading) in order of precedence. A reading gives (first, last), or None for words that are no date."""
    date_words = spanish["date"]
    relative = words.folded_keys(date_words["relative"])
    months = words.folded_keys(date_words["months"])
    units = words.folded_keys(date_words["units"])
    numbers = words.folded_keys(spanish["numbers"])
    weekdays = [words.fold(name) for name in date_words["weekdays"]]

    month = f"(?P<month>{words.any_of(months)})"
    year = rf"(?: {words.any_of(date_words['of_year'])} (?P<year>\d{{4}}))?"
    article = words.any_of(date_words["articles"])
    weekday = f"(?P<weekday>{words.any_of(weekdays)})"
    lead = f"(?:{words.any_of(date_words['leads'])} )?"

    def in_units(match):
        count = numbers.get(match["count"]) or int(match["count"])
        if count > _MOST_UNITS:
            return None
        return _single(today + timedelta(days=count * units[match["unit"]]))

    def from_to(match):
        first_day, last_day = int(match["first"]), int(match["last"])
        if match["month"] is None:
            first = _next_day_of_month(first_day, today)
            last = first and _next_day_of_month(last_day, first)
        else:
            number = months[match["month"]]
            first = _named_date(first_day, number, match["year"], today)
            last = first and _date(first.year, number, last_day)
        return (first, last) if first and last and first <= last else None

    def next_weekday(match):
        ahead = (weekdays.index(match["weekday"]) - today.weekday() - 1) % 7 + 1
        return _single(today + timedelta(days=ahead))

    any_weekday = words.any_of(weekdays)
    rules = [
        (rf"{words.any_of(date_words['morning'])} {words.any_of(relative)}", _no_day),
        # «del lunes al viernes» is neither of the two.
        (
            f"{words.any_of(date_words['range_from'])} {any_weekday} "
            f"{words.any_of(date_words['range_to'])} {any_weekday}",
            lambda _: None,
        ),
        (
            f"(?P<relative>{words.any_of(relative)})",
            lambda match: _single(today + timedelta(days=relative[match["relative"]])),
        ),
        (
            rf"{words.any_of(date_words['in'])} (?P<count>\d{{1,9}}|{words.any_of(numbers)}) "
            rf"(?P<unit>{words.any_of(units)})",
            in_units,
        ),
        (
            rf"{words.any_of(date_words['range_from'])} (?P<first>{_NAMED_DAY_NUMBER}{_NO_ORDINAL}) "
            rf"{words.any_of(date_words['range_to'])} (?P<last>{_NAMED_DAY_NUMBER}{_NO_ORDINAL})(?: de {month}{year})?",
            from_to,
        ),
    ]
    for part in spanish["ranges"].values():
        rules.append(
            (
                f"{lead}{words.any_of(part['words'])} {month}{year}",
                lambda match, part=part: _part_of_month(
                    part["first"], part["last"], months[match["month"]], match["year"], today
                ),
            )
        )
    rules += [
        (
            lead + words.any_of(date_words["month_end"]),
            lambda _: _single(date(today.year, today.month, monthrange(today.year, today.month)[1])),
        ),
        (lead + words.any_of(date_words["year_end"]), lambda _: _single(date(today.year, 12, 31))),
        (
            rf"(?:{article} )?(?:{words.any_of(weekdays)} )?(?P<day>{_NAMED_DAY_NUMBER})[°º]? de {month}{year}",
            lambda match: _single(_named_date(int(match["day"]), months[match["month"]], match["year"], today)),
        ),
        (
            rf"{article} (?:{words.any_of(weekdays)} )?(?P<day>{_DAY})",
            lambda match: _single(_next_day_of_month(int(match["day"]), today)),
        ),
        # Days written in figures are not read. Before the weekday rule, which would take «el lunes 15/03».
        # shortcut: «cuota 3/12» and «el 2-1» can't be told from a date by their digits, and «15/3» with no
        # article or year is left as words, so that «24/7» stays. The other way round, «el 1/20 de cloro» and
        # «llamar 12-5-20» are refused too, and their time is not read.
        (
            rf"(?:{article} (?:{any_weekday} )?{_DAY_OF_MONTH}(?:/\d{{1,2}}|-{_MONTH_NUMBER})(?:[/-]\d{{2,4}})?"
            rf"|\d{{1,2}}/(?:0[1-9]|1[0-2])(?:/\d{{2,4}})?"
            rf"|{_DAY_OF_MONTH}[/-]{_MONTH_NUMBER}[/-](?:\d{{4}}|\d{{2}}))(?![/-]?\d)",
            lambda _: None,
        ),
        (f"{article} {weekday}", next_weekday),
        (
            f"{words.any_of(date_words['month_leads'])} {month}{year}",
            lambda match: _part_of_month(1, 31, months[match["month"]], match["year"], today),
        ),
    ]
    return rules


def _spoils(date_words: dict) -> re.Pattern[str]:
    """What may follow a day and make it another one: «pasado», a year with no «de», or «al 15/03»."""
    return re.compile(
        rf" {words.any_of(date_words['unread'])}(?!\w)(?! {words.any_of(date_words['relative'])})"
        r"|,? (?:19|20)\d\d(?![\w.,:/])"
        rf"| {words.any_of(date_words['range_to'])} \d{{1,2}}[/-]\d"
    )


def days(text, today):
    """The days and ranges in the text, in its order. Quotes and amounts are masked before this."""
    return _days(text, today)[0]


def _days(text: str, today: date) -> tuple[list[Day], list[int]]:
    """(days, where the words of each refused day start)."""
    folded = words.fold(text)
    spanish = words.load()
    date_words = spanish["date"]
    spoils = _spoils(date_words)
    taken, found, refused = [], [], []
    for pattern, reading in _rules(spanish, today):
        for match in re.finditer(rf"(?<!\w){pattern}(?!\w)", folded):
            start, end = match.span()
            if any(start < other_end and other_start < end for other_start, other_end in taken):
                continue
            # Words that are no date are taken too, so a shorter rule does not read a piece of them.
            taken.append((start, end))
            if not spoils.match(folded, end) and (value := reading(match)):
                found.append(Day(*value, start, end))
            elif reading is not _no_day:
                refused.append(start)
    return sorted(found, key=lambda day: day.start), refused


def _hours(hour, period):
    """The hours of a 24-hour day the number may mean, or nothing."""
    if period is None:
        if hour > 23:
            return ()
        return (hour % 12, hour % 12 + 12) if 1 <= hour <= 12 else (hour,)
    if not 1 <= hour <= (12 if period == "morning" else 23):
        return ()
    if period == "morning":
        return (hour % 12,)
    if hour > 12:
        return (hour,)
    if period == "night":
        # «12 de la noche» is midnight, and «1 de la noche» the small hours.
        return (hour % 12,) if hour < 6 or hour == 12 else (hour + 12,)
    return (hour % 12 + 12,)


def _times(folded, spanish, role_before):
    """The clock times in the text, in its order."""
    clock = spanish["clock"]
    periods = {words.fold(word): period for period, group in clock["periods"].items() for word in group}
    past = words.folded_keys(clock["past"])
    currencies = [word for group in spanish["currencies"].values() for word in group]
    said = (
        r"(?<![\w.,:/$])(?:(?P<at>(?:a )?(?:las|la)) )?(?P<hour>\d{1,2})"
        rf"(?::(?P<minute>\d{{2}})| y (?P<past>{words.any_of(past)}))?"
        rf"(?(at)(?: {words.any_of(clock['hour_words'])}(?!\w))?)"
        rf"(?: ?(?P<period>{words.any_of(periods)}))?(?!\w)"
    )
    # What may follow a number and make it not a time, or one only partly understood.
    spoils = re.compile(
        rf"[.,:h-]\d| {words.any_of(clock['unread'])} "
        rf"(?:\d|(?:{words.any_of(spanish['numbers'])}|{words.any_of(clock['vague'])})(?!\w))"
        rf"| ?{words.any_of(currencies)}(?!\w)"
    )

    hour = rf"(?:las? )?\d{{1,2}}(?::\d\d)?(?: ?{words.any_of(periods)})?"
    span_from, span_to = words.any_of(clock["span_from"]), words.any_of(clock["span_to"])
    spans = [match.span() for match in re.finditer(rf"(?<!\w){span_from} {hour} {span_to} {hour}(?!\w)", folded)]

    found = []
    for match in re.finditer(said, folded):
        if any(start <= match.start() < end for start, end in spans):
            continue
        at, period = match["at"], match["period"]
        if not (at and at.startswith("a ")):
            # Without «a las», «en la mañana» is too loose, and «las 3» needs a role word: «antes de las 3».
            if period:
                if period.startswith(("en ", "por ")) and not at:
                    continue
            elif not (at and role_before(match.start())[0]):
                continue
        if spoils.match(folded, match.end()):
            continue
        bare = at and at.startswith("a ") and not (period or match["minute"] or match["past"])
        if bare and _PLURAL.match(folded, match.end()):
            continue
        minute = past[match["past"]] if match["past"] else int(match["minute"] or 0)
        hours = _hours(int(match["hour"]), periods.get(period))
        if hours and minute < 60:
            found.append(_Time(hours, minute, *match.span()))
    for match in re.finditer(rf"(?<!\w){words.any_of(clock['noon'])}(?!\w)", folded):
        found.append(_Time((12,), 0, *match.span()))
    return sorted(found, key=lambda time: time.start)


def _instants(time, day, now, zone, asleep):
    """(at, other) of a clock time, on `day` or the next such time. None when that day's time is past."""
    today = now.astimezone(zone).date()
    on = [day] if day else [today, today + timedelta(days=1)]
    ahead = sorted(
        instant
        for each in on
        for hour in time.hours
        if (instant := datetime(each.year, each.month, each.day, hour, time.minute, tzinfo=zone)) > now
    )
    if not ahead:
        return None
    if len(time.hours) == 1:
        return ahead[0], None
    at = next((instant for instant in ahead if not asleep(instant)), ahead[0])
    return at, next((instant for instant in ahead if instant.hour != at.hour), None)


def dates(text, now, zone, asleep, default_day=None, repeats=False, repeat_refused: bool = False):
    """{role: Day} of the dates read: `due`, `start`, `on`. A span includes the role words.

    «esta semana» is today to Sunday.

    `now` is an instant, `zone` the user's, and `asleep(instant)` says whether they sleep then. A time with
    no day written is on `default_day`, when given. With `repeats`, «hasta …» is no date of the item.
    When a day, or a repeat (`repeat_refused`), was refused, a time with no other day is not read.
    """
    spanish = words.load()
    date_words = spanish["date"]
    units = words.folded_keys(date_words["units"])
    numbers = words.folded_keys(spanish["numbers"])
    text = unicodedata.normalize("NFC", text)
    folded = words.fold(text)
    today = now.astimezone(zone).date()

    remind = rf"(?:{words.remind_verbs(spanish)}\s+)?"
    offset = (
        rf"(?<!\w){remind}(?P<count>\d{{1,9}}|{words.any_of(numbers)}) (?P<unit>{words.any_of(units)}) "
        rf"{words.any_of(date_words['before'])}(?!\w)"
    )
    anchored_offset = re.compile(rf"(?P<words>{offset})\s+$")
    before = {
        role: re.compile(rf"(?<!\w){remind}{words.any_of(date_words[role])}\s+$") for role in ("due", "start", "on")
    }
    remind_before = re.compile(rf"(?<!\w){words.remind_verbs(spanish)}\s+$")

    def reach(start):
        return max(0, start - _ROLE_REACH)

    until = re.compile(rf"(?<!\w){words.any_of(date_words['until'])}\s+$")

    def ends_the_series(start):
        return repeats and bool(until.search(folded, reach(start), start))

    def role_before(start):
        """(role, where its words start) of the words just before; no role words: (None, start)."""
        for role, pattern in before.items():
            if match := pattern.search(folded, reach(start), start):
                return role, match.start()
        match = remind_before.search(folded, reach(start), start)
        return None, match.start() if match else start

    times = _times(folded, spanish, role_before)
    for time in times:
        text = text[: time.start] + " " * (time.end - time.start) + text[time.end :]

    found, on_days, offsets = {}, [], []
    read_days, refused = _days(text, today)
    for day in read_days:
        if ends_the_series(day.start):
            continue
        if match := anchored_offset.search(folded, reach(day.start), day.start):
            offsets.append((match, match.end("words"), day))
            continue
        role, start = role_before(day.start)
        day = replace(day, start=start)
        if role in ("due", "start"):
            found.setdefault(role, day)
        else:
            on_days.append(day)

    anchored = {match.start() for match, _, _ in offsets}
    offsets += [(match, match.end(), None) for match in re.finditer(offset, folded) if match.start() not in anchored]
    offsets.sort(key=lambda each: each[0].start())

    # The day a first offset is written before is the event; else the earliest day with no role words.
    event = offsets[0][2] if offsets else None
    if event or on_days:
        found["on"] = event or min(on_days, key=lambda day: day.first)
    if offsets:
        match, end, _ = offsets[0]
        event = found.get("on") or found.get("due")
        count = numbers.get(match["count"]) or int(match["count"])
        if event and count <= _MOST_UNITS:
            start = event.first - timedelta(days=count * units[match["unit"]])
            found.setdefault("start", Day(start, start, match.start(), end))

    day_refused = any(not ends_the_series(start) for start in refused)
    if (day_refused or repeat_refused) and not found and not default_day:
        return found
    for time in times:
        if ends_the_series(time.start):
            continue
        role, start = role_before(time.start)
        if role in (None, "on"):
            # The day written nearest to the time, else the time is `on`.
            role = min(
                found,
                key=lambda name: max(found[name].start - time.end, time.start - found[name].end, 0),
                default="on",
            )
        elif role not in found and "on" in found:
            found[role] = found.pop("on")
        day = found.get(role)
        if day and day.at:
            continue
        if not (instants := _instants(time, day.first if day else default_day, now, zone, asleep)):
            continue
        at, other = instants
        span = (start, time.end)
        day = day or Day(at.date(), at.date(), *span)
        found[role] = replace(day, first=at.date(), last=at.date(), at=at, other=other, time=span)

    # «esta semana» is the loosest date: only when nothing else says when.
    if found or times or refused or repeats or repeat_refused:
        return found
    this_week = re.compile(rf"(?<!\w){words.any_of(date_words['this_week'])}(?!\w)")
    spoils = _spoils(date_words)
    not_after = re.compile(rf"\s+{words.any_of(date_words['this_week_not_after'])}(?!\w)")
    not_before = re.compile(rf"(?<!\w){words.any_of(date_words['this_week_not_before'])}\s+$")
    denied_after_comma = re.compile(
        rf"\s*,\s*{words.any_of(date_words['this_week_denied_after_comma'])}(?=[^\S\n]*(?:$|[^\w \t?]))"
    )
    infinitive = re.compile(rf"\s+{words.INFINITIVE}")
    for match in this_week.finditer(folded):
        after = not_after.match(folded, match.end())
        # «esta semana no olvidar …» says what not to do this week, not that it is another one.
        if after and after[0].endswith(" no") and infinitive.match(folded, after.end()):
            after = None
        denied = (
            after
            or denied_after_comma.match(folded, match.end())
            or not_before.search(folded, reach(match.start()), match.start())
        )
        if not denied and not spoils.match(folded, match.end()):
            role, start = role_before(match.start())
            # «hasta esta semana» names one end: its words stay outside the span.
            start = start if role in (None, "on") else match.start()
            found["on"] = Day(today, today + timedelta(days=6 - today.weekday()), start, match.end())
            break
    return found
