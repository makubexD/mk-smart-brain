"""How a message asks to be followed up: repeats, pace, ignoring and urgency (spec section 4)."""

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from brain import words

# The longest repeat or pace `follow-up` takes.
_MOST_UNITS = 1000


@dataclass(frozen=True)
class Found:
    """One thing read: its kind, its value, and where its words are. `on` is the first day «cada lunes» means."""

    kind: str
    value: object = field(repr=False)
    start: int
    end: int
    on: date | None = None


def read(text, today):
    """What the message says about follow-up, in its order; the first of a kind takes it."""
    spanish = words.load()
    repeat = spanish["repeat"]
    units = words.folded_keys(repeat["units"])
    numbers = words.folded_keys(spanish["numbers"])
    weekdays = [words.fold(name) for name in spanish["date"]["weekdays"]]
    folded = words.fold(text)

    remind = rf"(?:{words.any_of(spanish['date']['remind'])} )?"
    every = words.any_of(repeat["every"])
    every_one = words.any_of(repeat["all"])
    daily = words.any_of(repeat["daily"])
    weekday = f"(?P<weekday>{words.any_of(weekdays)})s?"
    count = rf"\d{{1,9}}|{words.any_of(numbers)}"

    def number(said):
        return numbers.get(said) or int(said)

    def pace(match):
        size = number(match["count"] or "1")
        return ("pace", {"every": size, "unit": "hour"}, None) if 1 <= size <= _MOST_UNITS else None

    def every_weekday(match):
        ahead = (weekdays.index(match["weekday"]) - today.weekday() - 1) % 7 + 1
        value = {"every": 1, "unit": "week", "repeat_from": "date", "up_to": None}
        return "repeat", value, today + timedelta(days=ahead)

    def every_units(match):
        size = number(match["count"] or "1")
        up_to = number(match["up_to"]) if match["up_to"] else None
        if not 1 <= size <= _MOST_UNITS or (up_to is not None and not size < up_to <= _MOST_UNITS):
            return None
        done = up_to is not None or match["at_least"] is not None
        value = {"every": size, "unit": units[match["unit"]], "repeat_from": "done" if done else "date", "up_to": up_to}
        return "repeat", value, None

    # (pattern, reading) in order of precedence; a reading gives (kind, value, first day), or None.
    rules = [
        (rf"(?:{daily} )?{every} (?:(?P<count>{count}) )?{words.any_of(repeat['hours'])}", pace),
        (rf"(?:{every}|{every_one}|{words.any_of(repeat['weekly'])}) {weekday}", every_weekday),
        (
            rf"(?P<at_least>{words.any_of(repeat['at_least'])} )?(?:{every}|{every_one}) "
            rf"(?:(?P<count>{count}) (?:{words.any_of(repeat['or'])} (?P<up_to>{count}) )?)?"
            rf"(?P<unit>{words.any_of(units)})",
            every_units,
        ),
        (daily, lambda match: ("repeat", {"every": 1, "unit": "day", "repeat_from": "date", "up_to": None}, None)),
        (words.any_of(repeat["escalate"]), lambda match: ("on_ignore", "escalate", None)),
        (words.any_of(repeat["never"]), lambda match: ("on_ignore", "never", None)),
        (words.any_of(repeat["urgent"]), lambda match: ("urgent", True, None)),
    ]

    taken, found = [], {}
    for pattern, reading in rules:
        for match in re.finditer(rf"(?<!\w){remind}(?:{pattern})(?!\w)", folded):
            start, end = match.span()
            if any(start < other_end and other_start < end for other_start, other_end in taken):
                continue
            taken.append((start, end))
            if read_as := reading(match):
                kind, value, on = read_as
                if kind not in found or start < found[kind].start:
                    found[kind] = Found(kind, value, start, end, on)
    return sorted(found.values(), key=lambda each: each.start)
