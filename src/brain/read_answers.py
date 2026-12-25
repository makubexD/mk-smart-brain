"""What the text of an answer to a question, or of a swipe-reply, says. Pure.

The whole text is the answer: words left over make it none.
"""

import re
from collections.abc import Callable
from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from brain import layout, read_dates, words

_EDGES = " .,;:!?¡¿"
_LAST_DAY_OF_A_MONTH = 31
# «8», «18:30».
HOUR_PATTERN = r"(?:[01]?\d|2[0-3])(?::[0-5]\d)?"
# A lunch said to start before this hour is in the afternoon: «1 a 2».
_EARLIEST_LUNCH_HOUR = 7


def day(
    text: str, now: datetime, zone: ZoneInfo, asleep: Callable[[datetime], bool]
) -> date | None:
    """The one day the text names, with no clock time."""
    spanish = words.load()
    said = _as_read_dates_takes_it(_core(text), spanish)
    found = list(read_dates.dates(said, now, zone, asleep).values())
    if len(found) != 1:
        return None
    [only] = found
    left = said[: only.start] + said[only.end :]
    if only.first != only.last or only.at or any(character.isalnum() for character in left):
        return None
    return only.first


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
    if kind != "sleep":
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
    months = words.folded_keys(date_words["months"])
    full = {number: name for name, number in months.items()}
    for number, short in enumerate(layout.say("months").split(), 1):
        months[words.fold(short)] = number
    if match := re.fullmatch(rf"(?:el )?(\d{{1,2}}) ({words.any_of(months)})", said):
        return f"{match[1]} de {full[months[match[2]]]}"
    return said
