"""Messages about what exists (spec section 6): a question, a payment or a change of schedule.

The words are in rules/es.toml. Only a whole message is one: inside a longer line the same words are part of an item.
"""

import re
from dataclasses import dataclass, field
from datetime import time
from decimal import Decimal

from brain import words

# Up to three words with no digit: «Rosa», «Juan Pérez».
_NAME = r"(?P<name>[^\W\d_]+(?: [^\W\d_]+){0,2})"
# «8», «18:30».
_HOUR = r"(?:[01]?\d|2[0-3])(?::[0-5]\d)?"


@dataclass(frozen=True)
class Question:
    """What is owed which way, with one person or in all."""

    direction: str
    name: str | None = field(repr=False, default=None)


@dataclass(frozen=True)
class Payment:
    """Money that was paid or given back. `currency` is None when none was said."""

    direction: str
    name: str = field(repr=False)
    amount: Decimal = field(repr=False)
    currency: str | None


@dataclass(frozen=True)
class DayOff:
    """A day or range not worked. `days` are the words that say when; None is today."""

    days: str | None = field(repr=False, default=None)


@dataclass(frozen=True)
class Week:
    """New working hours."""

    starts: time
    ends: time


@dataclass(frozen=True)
class Zone:
    """Where the user says they are."""

    zone: str


About = Question | Payment | DayOff | Week | Zone


def _whole(template, folded, spanish):
    """The match of the whole message with a phrase of the words file, or None."""
    possessive = words.any_of(spanish["person"]["possessive"])
    slots = {
        "{amount}": words.amount_pattern(spanish),
        "{name}": rf"(?:{possessive} )?{_NAME}",
        "{city}": rf"(?P<city>{words.any_of(spanish['about']['cities'])})",
        "{from}": rf"(?P<from>{_HOUR})",
        "{to}": rf"(?P<to>{_HOUR})",
        # Ending in another character than the marks after it, so a long run of spaces is read once.
        "{days}": r"(?P<days>.*?[^\s?!.])",
    }
    pieces = re.split(r"(\{\w+\})", words.fold(template))
    body = "".join(slots.get(piece) or re.escape(piece) for piece in pieces)
    return re.fullmatch(rf"[\s¿¡]*{body}[\s?!.]*", folded)


def _time(said):
    hour, _, minute = said.partition(":")
    return time(int(hour), int(minute or 0))


def _hours(start, end):
    """The hours said, an end before the start being of the afternoon when that comes after it: «de 8 a 5»."""
    starts, ends = _time(start), _time(end)
    if ends <= starts and ends.hour < 12 and ends.replace(hour=ends.hour + 12) > starts:
        ends = ends.replace(hour=ends.hour + 12)
    return Week(starts, ends)


def _schedule(message, folded, spanish):
    phrases = spanish["about"]["schedule"]
    for kind, templates in phrases.items():
        for template in templates:
            if not (match := _whole(template, folded, spanish)):
                continue
            if kind == "day_off_today":
                return DayOff()
            if kind == "day_off":
                return DayOff(message[slice(*match.span("days"))])
            if kind == "week":
                return _hours(match["from"], match["to"])
            return Zone(words.folded_keys(spanish["about"]["cities"])[match["city"]])
    return None


def read(message):
    """What the message is about, or None. `message` is NFC text."""
    spanish = words.load()
    folded = words.fold(words.mask(message))
    for direction, templates in spanish["about"]["questions"].items():
        for template in templates:
            if match := _whole(template, folded, spanish):
                name = message[slice(*match.span("name"))] if "{name}" in template else None
                return Question(direction, name)
    for direction, templates in spanish["about"]["payments"].items():
        for template in templates:
            if match := _whole(template, folded, spanish):
                amount, currency = words.amount_of(match, spanish)
                if amount:
                    return Payment(direction, message[slice(*match.span("name"))], amount, currency)
    return _schedule(message, folded, spanish)
