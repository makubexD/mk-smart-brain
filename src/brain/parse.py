"""A message read into parts and a title. Pure: what it may know of the user is given to it."""

import re
import unicodedata
from dataclasses import dataclass, field, replace

from brain import words
from brain.read_dates import dates
from brain.read_follow import read as read_follow
from brain.read_links import mask_names
from brain.read_links import read as read_links
from brain.read_money import read as read_money


@dataclass(frozen=True)
class Known:
    """What the parser may know of the user: (id, names), (id, name), (id, words) and their own settings.

    `pay_items` are the ids of the repeating items that are their pay, and `held` the open (item id, person id,
    currency) of what they keep for someone.
    """

    people: list = field(repr=False, default_factory=list)
    projects: list = field(repr=False, default_factory=list)
    categories: list = field(repr=False, default_factory=list)
    work_words: list = field(repr=False, default_factory=list)
    currency: str = "PEN"
    pay_items: list = field(repr=False, default_factory=list)
    held: list = field(repr=False, default_factory=list)


@dataclass(frozen=True)
class Part:
    """One thing read. `value` is ready to be stored; `spans` are the words it takes out of the title."""

    kind: str
    value: dict = field(repr=False)
    spans: tuple = ()


@dataclass(frozen=True)
class Reading:
    parts: tuple
    title: str = field(repr=False)
    # The title had every part taken its words, those a sentence needs too.
    bare: str = field(default="", repr=False)


def _spans(*spans):
    """The spans that hold something: an empty one leaves its words in the title."""
    return tuple((start, end) for start, end in spans if start < end)


def _blank(text, spans):
    for start, end in spans:
        text = text[:start] + " " * (end - start) + text[end:]
    return text


def title(message, parts):
    """The message without the words the parts took, or the whole line when nothing would be left."""
    spans = [span for part in parts for span in part.spans]
    if not spans:
        return message
    left = " ".join(_blank(message, spans).split())
    left = re.sub(r" (?=[,;:.])", "", left)
    left = re.sub(r"([,;:])[,;:]+", r"\1", left).strip(" ,;:")
    return left if any(character.isalnum() for character in left) else message


def _in_sentence(part, folded, spanish):
    """Whether its own words or those around it make the sentence need them: «los 900 dólares que …»."""
    if not part.spans:
        return False
    start = min(start for start, _ in part.spans)
    end = max(end for _, end in part.spans)  # A date with a clock time ends after the time.
    lists = spanish["title"]
    if part.kind == "turn":
        return bool(re.compile(words.any_of(spanish["turn"]["now_kept"])).match(folded, start))

    def follows(name):
        return re.compile(rf"\s+{words.any_of(lists[name])}(?!\w)").match(folded, end)

    if part.kind == "amount":
        before = rf"(?<!\w){words.any_of(lists['amount_after'])}\s+$"
        return bool(re.search(before, folded[:start]) or follows("amount_before"))
    if part.kind == "date":
        # «esta semana» is too loose a date to leave the title without it.
        this_week = re.search(words.any_of(spanish["date"]["this_week"]), folded[start:end])
        return bool(this_week or follows("date_before"))
    return part.kind == "moment" and part.value["moment"] == "free" and bool(follows("free_before"))


def _date_part(role, day):
    value = {
        "role": role,
        "first": day.first.isoformat(),
        "last": day.last.isoformat(),
        "at": day.at and day.at.isoformat(),
        "other": day.other and day.other.isoformat(),
    }
    # A time alone has one span for both.
    return Part("date", value, _spans(*sorted({(day.start, day.end), day.time or (day.start, day.end)})))


def _follow_part(found, days, text):
    spans = _spans((found.start, found.end), *found.also)
    if found.kind in ("repeat", "pace"):
        return Part(found.kind, found.value, spans)
    if found.kind == "turn":
        value = {**found.value, "anchor": found.value["anchor"].isoformat(), "name": text[slice(*found.name)]}
        return Part("turn", value, spans)
    if found.kind == "trip":
        # A trip with no day written is not offered.
        return Part("trip", {"day": days["on"].first.isoformat()}) if "on" in days else None
    named = {"on_ignore": "on_ignore", "wait": "for", "moment": "moment"}
    value = {named[found.kind]: found.value} if found.kind in named else {}
    return Part(found.kind, value, spans)


def read(message, now, zone, known, asleep):
    """The parts of a message and its title. Amounts are read first, so money is never a date."""
    message = unicodedata.normalize("NFC", message)
    today = now.astimezone(zone).date()
    masked = words.mask(message)

    names = [name for _, listed in known.people for name in listed]
    money = read_money(masked, known.currency, names)
    text = _blank(masked, [(money.start, money.end)]) if money else masked

    refused: list[int] = []
    follow = read_follow(text, today, known.work_words, refused)
    text = _blank(text, [span for found in follow for span in _spans((found.start, found.end), *found.also)])
    weekday = next((found.on for found in follow if found.on), None)
    repeats = any(found.kind in ("repeat", "pace") for found in follow)
    days = dates(mask_names(text, known.people), now, zone, asleep, weekday, repeats, bool(refused))

    parts = [_date_part(role, day) for role, day in days.items()]
    if weekday and "on" not in days:
        day = weekday.isoformat()
        parts.append(Part("date", {"role": "on", "first": day, "last": day, "at": None, "other": None}))
    parts += [part for found in follow if (part := _follow_part(found, days, message))]

    if money:
        if money.direction:
            parts.append(Part("money", {"direction": money.direction, "currency": money.currency}))
        else:
            parts.append(Part("direction", {"currency": money.currency}))
        # A repeating item records no amount at capture: the sum stays in the title.
        if not any(found.kind == "repeat" for found in follow):
            value = {"amount": str(money.amount), "currency": money.currency}
            parts.append(Part("amount", value, ((money.start, money.end),)))

    # Words read as a date are no person's name.
    undated = _blank(masked, [span for part in parts if part.kind == "date" for span in part.spans])
    for found in read_links(undated, known.people, known.projects, known.categories, money is not None):
        value = {}
        if found.kind == "person":
            value = {"people": [str(each) for each in found.value["people"]], "role": found.value["role"]}
        elif found.kind == "new_person":
            value = found.value
        elif found.kind in ("project", "category"):
            value = {found.kind: str(found.value[found.kind])}
        parts.append(Part(found.kind, value, _spans((found.start, found.end))))
    # Only the title keeps those words: the readers above have them hidden all the same.
    spanish, folded = words.load(), words.fold(message)
    kept = tuple(replace(part, spans=()) if _in_sentence(part, folded, spanish) else part for part in parts)
    return Reading(kept, title(message, kept), title(message, parts))
