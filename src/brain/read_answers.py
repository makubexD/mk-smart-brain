"""What the text of an answer to a question, or of a swipe-reply, says. Pure.

The whole text is the answer: words left over make it none.
"""

import re
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from brain import layout, read_dates, words

_EDGES = " .,;:!?¡¿"
_LAST_DAY_OF_A_MONTH = 31
# «8», «18:30».
HOUR_PATTERN = r"(?:[01]?\d|2[0-3])(?::[0-5]\d)?"
# A lunch said to start before this hour is in the afternoon: «1 a 2».
_EARLIEST_LUNCH_HOUR = 7
_LONGEST_ACROSS_NEW_YEAR = timedelta(days=183)


def day(
    text: str, now: datetime, zone: ZoneInfo, asleep: Callable[[datetime], bool]
) -> date | None:
    """The one day the text names, with no clock time."""
    _, only = _only_date(_core(text), now, zone, asleep)
    return only.first if only and only.first == only.last else None


def _only_date(
    core: str, now: datetime, zone: ZoneInfo, asleep: Callable[[datetime], bool]
) -> tuple[str, read_dates.Day | None]:
    """The date or range the whole text is, with no clock time, and its role: `on`, `start` or `due`."""
    said = _as_read_dates_takes_it(core, words.load())
    found = list(read_dates.dates(said, now, zone, asleep).items())
    if len(found) != 1:
        return "", None
    [(role, only)] = found
    left = said[: only.start] + said[only.end :]
    if only.at or any(character.isalnum() for character in left):
        return "", None
    return role, only


def _range(
    first: tuple[int, int], last: tuple[int, int], years: tuple[str | None, str | None], today: date
) -> tuple[date, date] | None:
    """The range between two (month, day), with the years said for them. With none, the first not over yet."""
    first_year, last_year = years
    wraps = first[0] > last[0]
    if last_year:
        starts_in = [int(first_year) if first_year else int(last_year) - wraps]
    else:
        starts_in = [int(first_year)] if first_year else range(today.year - 1, today.year + 2)
    for year in starts_in:
        if year not in read_dates.YEARS or (last_year and int(last_year) not in read_dates.YEARS):
            continue
        start = _dated(year, *first)
        end = _dated(int(last_year) if last_year else year + wraps, *last)
        if start is None or end is None or not timedelta() <= end - start:
            continue
        # «del 2 de marzo al 1 de febrero» is backwards, not eleven months.
        if wraps and end - start > _LONGEST_ACROSS_NEW_YEAR:
            continue
        if last_year or first_year or end >= today:
            return start, end
    return None


def _dated(year: int, month: int, day_number: int) -> date | None:
    try:
        return date(year, month, day_number)
    except ValueError:
        return None


def days(text: str, now: datetime, zone: ZoneInfo) -> tuple[date, date] | None:
    """The first and last day when the whole text is a date or a range, with no clock time.

    Beyond what `read_dates` takes: a range across months, one with no «del», and one already started, which is
    this year's while its end is not past.
    """
    spanish = words.load()
    months = _months(spanish)
    month = words.any_of(months)
    of_year = words.any_of(spanish["date"]["of_year"])
    first_part, last_part = (
        rf"(?P<{name}>\d{{1,2}})(?: (?:de )?(?P<{name}_month>{month})(?: {of_year} (?P<{name}_year>\d{{4}}))?)?"
        for name in ("first", "last")
    )
    said = _core(text)
    today = now.astimezone(zone).date()
    if match := re.fullmatch(rf"(?:del )?{first_part} al {last_part}", said):
        first, last = int(match["first"]), int(match["last"])
        if match["last_month"]:
            last_month = months[match["last_month"]]
            first_month = months[match["first_month"]] if match["first_month"] else last_month
            years = (match["first_year"], match["last_year"])
            return _range((first_month, first), (last_month, last), years, today)
        if match["first_month"]:
            return None
        this_month = _dated(today.year, today.month, first), _dated(today.year, today.month, last)
        if None not in this_month and today.day <= last and first <= last:
            return this_month
        # Over this month: read as the same words with «del».
        said = f"del {said.removeprefix('del ')}"
    role, only = _only_date(said, now, zone, lambda instant: False)
    # «hasta el 5» and «desde el 5» name one end of a range, not a day.
    return (only.first, only.last) if only and role == "on" else None


def amount(text: str) -> tuple[Decimal, str | None] | None:
    """The one amount the text is, above 0, and its currency if it says one."""
    spanish = words.load()
    said = words.fold(text).strip().rstrip(_EDGES)
    if not (match := re.fullmatch(words.amount_pattern(spanish), said)):
        return None
    value, currency = words.amount_of(match, spanish)
    return (value, currency) if value > 0 else None


def day_of_month(text: str) -> int | None:
    match = re.fullmatch(r"(?:el )?(\d{1,2})", _core(text))
    number = int(match[1]) if match else 0
    return number if 1 <= number <= _LAST_DAY_OF_A_MONTH else None


def hours(text: str, kind: str) -> tuple[time, time] | None:
    """The start and end the text is, for a block of `kind`. Sleep is read as written."""
    pattern = rf"(?:de )?({HOUR_PATTERN}) ?(?:a|-) ?({HOUR_PATTERN})"
    if not (match := re.fullmatch(pattern, _core(text))):
        return None
    starts, ends = clock(match[1]), clock(match[2])
    if kind == "lunch" and starts.hour < _EARLIEST_LUNCH_HOUR:
        starts = starts.replace(hour=starts.hour + 12)
    # An end of midnight is as written: «9 a 0».
    if kind != "sleep" and ends.hour:
        ends = afternoon_end(starts, ends)
    return (starts, ends) if starts != ends else None


def clock(said: str) -> time:
    """The time of what `HOUR_PATTERN` matched."""
    hour, _, minute = said.partition(":")
    return time(int(hour), int(minute or 0))


def afternoon_end(starts: time, ends: time) -> time:
    """The end, taken as of the afternoon when it is not after the start and that puts it after: «de 8 a 5»."""
    if ends <= starts and ends.hour < 12 and ends.replace(hour=ends.hour + 12) > starts:
        return ends.replace(hour=ends.hour + 12)
    return ends


def is_done(text: str) -> bool:
    said = " ".join(re.sub(r"[^\w ]", " ", words.fold(text)).split())
    return said in [words.fold(phrase) for phrase in words.load()["reply"]["done"]]


def _core(text: str) -> str:
    """The folded text without the punctuation around it."""
    return words.fold(text).strip(_EDGES)


def _as_read_dates_takes_it(said: str, spanish: dict) -> str:
    """«viernes» and «12 ene» are answers, which `read_dates` reads only as «el viernes» and «12 de enero»."""
    date_words = spanish["date"]
    if said in [words.fold(name) for name in date_words["weekdays"]]:
        return f"el {said}"
    full = {number: name for name, number in words.folded_keys(date_words["months"]).items()}
    months = _months(spanish)
    if match := re.fullmatch(rf"(?:el )?(\d{{1,2}}) ({words.any_of(months)})", said):
        return f"{match[1]} de {full[months[match[2]]]}"
    return said


def _months(spanish: dict) -> dict[str, int]:
    """Each month by its name and by the short one the bot writes."""
    months = words.folded_keys(spanish["date"]["months"])
    for number, short in enumerate(layout.say("months").split(), 1):
        months[words.fold(short)] = number
    return months
