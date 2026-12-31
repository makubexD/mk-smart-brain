"""A message read into parts and a title. Pure: what it may know of the user is given to it."""

import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field, replace

from brain import words
from brain.read_dates import dates
from brain.read_follow import read as read_follow
from brain.read_links import mask_names
from brain.read_links import read as read_links
from brain.read_money import Money
from brain.read_money import read as read_money
from brain.words import Found

# Where a piece of a message ends: a line break, or a mark with a space or nothing after it.
_PIECE_END = re.compile(r"\n|[,;.](?=\s|$)")
# A request leaves the title only with one of these: it says when to remind.
_WHEN_KINDS = ("date", "repeat", "pace", "wait", "moment")
# The word after a request leaves only with one of these: «en las noches que pueda» needs it.
_HANGING_KINDS = ("date", "repeat", "pace", "wait")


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
    # The title if every part took its words, even those a sentence needs.
    bare: str = field(repr=False)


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


def _in_sentence(part: Part, folded: str, spanish: dict, date_starts: set[int]) -> bool:
    """Whether its own words or those around it make the sentence need them: «los 900 dólares que …»."""
    if not part.spans:
        return False
    start = min(start for start, _ in part.spans)
    end = max(end for _, end in part.spans)
    lists = spanish["title"]

    def follows(name: str, at: int) -> re.Match[str] | None:
        return re.compile(rf"\s+{words.any_of(lists[name])}(?!\w)").match(folded, at)

    def precedes(name: str) -> bool:
        return bool(re.search(rf"(?<!\w){words.any_of(lists[name])}\s+$", folded[:start]))

    if part.kind == "turn":
        return bool(re.compile(words.any_of(spanish["turn"]["now_kept"])).match(folded, start))
    # «que vence el viernes», «que es urgente»: without them «que» would be left hanging.
    if precedes("any_after"):
        return True
    if part.kind == "urgent":
        return precedes("urgent_after")
    if part.kind == "amount":
        found = follows("amount_before", end)
        # «100 soles desde el 5»: a start date takes its own words.
        starts_a_date = bool(found) and end + len(found[0]) - len(found[0].lstrip()) in date_starts
        return precedes("amount_after") or bool(found and not starts_a_date)
    if part.kind == "date":
        # «esta semana» is too loose a date to leave the title without it.
        this_week = re.search(words.any_of(spanish["date"]["this_week"]), folded[start:end])
        # After the day or after its time.
        return bool(this_week) or any(follows("date_before", each) for _, each in part.spans)
    return part.kind == "moment" and part.value["moment"] == "free" and bool(follows("free_before", end))


# The most characters of fillers looked at before a sleep note.
_LEADS_REACH = 60


def pieces(masked: str, spans: list) -> list[tuple[int, int]]:
    """Where each piece starts and ends. A mark among a part's words ends none: «8 p.m.»."""
    pieces, start = [], 0
    for mark in _PIECE_END.finditer(masked):
        if not any(first <= mark.start() < last for first, last in spans):
            pieces.append((start, mark.start()))
            start = mark.end()
    return [*pieces, (start, len(masked))]


def _sleep_note(hidden: str, masked: str, spans: list, lists: dict) -> tuple:
    """Where each note not to be told anything while asleep is, and never the rest of its piece."""
    notes = []
    for start, end in pieces(masked, spans):
        piece = hidden[start:end]
        said = [
            [match.span() for match in re.finditer(rf"(?<!\w){words.any_of(lists[name])}(?!\w)", piece)]
            for name in ("sleep", "no_notice")
        ]
        if all(said):
            (first, inner), (outer, last) = sorted([said[0][0], said[1][0]])
            # «cuando duermo para no molestar a Bruno» is something to do, not a note to the app.
            between = rf"(?:(?<!\w){words.any_of(lists['sleep_leads'] + lists['fillers'])}(?!\w)|[^\w])*"
            if not re.fullmatch(between, piece[inner:outer]):
                continue
            # Looked for close by: a long run of fillers would be read again from every one of them.
            reach = max(0, first - _LEADS_REACH)
            lead = re.compile(rf"(?:(?<!\w){words.any_of(lists['sleep_leads'])}\s+)*$").search(piece[reach:first])
            notes.append((start + reach + lead.start(), start + last))
    return tuple(notes)


def _after_wait(span: tuple[int, int], folded: str, hidden: str, spanish: dict) -> tuple:
    """The spans after a wait that leave with it: the pay's own words, and «también» after one that opens."""
    start, end = span
    found = []
    pay = rf"\s+(?P<word>{words.any_of(spanish['wait']['pay_named'])})(?!\w)"
    if match := re.compile(pay).match(hidden, end):
        found.append(match.span("word"))
        end = match.end()
    also = rf"\s+(?P<word>{words.any_of(spanish['title']['wait_also'])})(?!\w)"
    if not folded[:start].strip() and (match := re.compile(also).match(hidden, end)):
        found.append(match.span("word"))
    return tuple(found)


def _hanging(parts: list, message: str, masked: str, spanish: dict) -> dict[int, tuple]:
    """{index: spans} of the words that would be left hanging without a part's: they leave with it."""
    lists = spanish["title"]
    folded, hidden = words.fold(message), words.fold(masked)
    found: dict[int, tuple] = {}
    for index, part in enumerate(parts):
        if part.kind == "wait" and part.spans:
            if left := _after_wait(part.spans[0], folded, hidden, spanish):
                found[index] = left
        elif part.kind == "turn" and part.spans:
            lead = rf"(?<!\w){words.any_of(lists['turn_leads'])}\s+$"
            if match := re.search(lead, hidden[: part.spans[0][0]]):
                found[index] = (match.span(),)
    for index, span in _after_requests(parts, message, hidden, spanish):
        found[index] = (*found.get(index, ()), span)
    paced = [index for index, part in enumerate(parts) if part.kind in ("pace", "repeat") and part.spans]
    spans = [span for part in parts for span in part.spans]
    if paced and (note := _sleep_note(hidden, masked, spans, lists)):
        found[min(paced, key=lambda index: parts[index].spans[0])] = note
    return found


def _after_requests(parts: list, message: str, hidden: str, spanish: dict) -> Iterator[tuple[int, tuple[int, int]]]:
    """(index, span) of the «que» after a part that asks to be reminded: «recuérdame mañana que …»."""
    lists = spanish["title"]
    asks = re.compile(rf"{words.remind_verbs(spanish)}(?!\w)")
    hanging = re.compile(rf"\s+(?P<word>{words.any_of(lists['request_hanging'])})(?!\w)")
    # There the word opens something that is said: «que estoy en casa», «que es cumple», «que viene».
    opens = [*lists["explanations"], *lists["date_before"], *spanish["date"]["this_week_not_after"]]
    said = re.compile(rf"\s+{words.any_of(opens)}(?!\w)")
    for index, part in enumerate(parts):
        if part.kind not in _HANGING_KINDS or not part.spans:
            continue
        # A date with a time has two spans: the word is looked for after the last one.
        end = max(last for _, last in part.spans)
        start = min(first for first, _ in part.spans)
        if not asks.match(hidden, start) or said.match(hidden, end) or not (match := hanging.match(hidden, end)):
            continue
        # As written: «qué» asks, and stays.
        if message[match.start("word") : match.end("word")].lower() in lists["request_hanging"]:
            yield index, match.span("word")


def _only_asks(left: str, said: str, start: int, spans: list, spanish: dict) -> bool:
    """Whether what no part took, `left` from `start` on, is fillers and at most an explanation."""
    lists = spanish["title"]
    explained = re.search(rf"(?<!\w){words.any_of(lists['explanations'])}(?!\w)", left)
    if explained:
        if any(first >= start + explained.start() for first, _ in spans):
            return False
        # Something to do, or someone named: the explanation is part of what is asked.
        rest = said[explained.start() :]
        if re.search(rf"(?<!\w){words.INFINITIVE}", left[explained.start() :]) or any(map(str.isupper, rest)):
            return False
        left = left[: explained.start()]
    left = re.sub(rf"(?<!\w){words.any_of(lists['fillers'])}(?!\w)", " ", left)
    return not any(character.isalnum() for character in left)


def _requests(parts: list, message: str, masked: str, spanish: dict, gone: list) -> dict[int, Part]:
    """{index: part} of the parts in a piece that only asks to be reminded, which leaves the title.

    The first of them also takes the words no part took, so that each still brings back its own when removed.
    `gone` are the spans of the words that leave anyway.
    """
    lists = spanish["title"]
    send = rf"{words.any_of(lists['send'])}(?: {words.any_of(lists['send_article'])})?"
    asks = rf"(?:{words.remind_verbs(spanish)}|{send} {words.any_of(lists['send_nouns'])})(?!\w)"
    request = re.compile(rf"\s*(?P<request>{asks})")
    folded, hidden = words.fold(message), words.fold(masked)
    spans = [span for part in parts for span in part.spans] + gone
    found: dict[int, Part] = {}
    for start, end in pieces(masked, spans):
        asked = request.match(hidden, start, end)
        if not asked:
            continue
        inside = [
            (min(first for first, _ in part.spans), index)
            for index, part in enumerate(parts)
            if any(start <= first < end for first, _ in part.spans)
        ]
        if not any(parts[index].kind in _WHEN_KINDS for _, index in inside):
            continue
        left = _blank(folded, [asked.span("request"), *spans])[start:end]
        if not _only_asks(left, message[start:end], start, spans, spanish):
            continue
        found.update((index, parts[index]) for _, index in inside)
        _, leader = min(inside)
        # With the mark that ends the piece, so that two do not meet: «regar;. ordenar».
        rest = _blank(folded[: end + 1], [(0, start), *spans])
        taken = tuple(word.span() for word in re.finditer(r"\S+", rest))
        found[leader] = replace(parts[leader], spans=parts[leader].spans + taken)
    return found


def _owner_unclear(links: list, masked: str, money: Money, spanish: dict) -> bool:
    """Whether money kept names «de mi tía» and also someone else: then it is nobody's, rather than the wrong one's."""
    person = spanish["person"]
    mine = rf"{words.any_of(person['possessive'])}\s+(?P<who>{words.any_of(person['kin'])})(?!\w)"
    folded = words.fold(masked)
    relatives = list(re.finditer(rf"(?<!\w)de\s+{mine}", folded))
    if not relatives:
        return False
    # «tía Carla» and «tía Rosa», or «tía Carla» and «tía»: the words that may be a name tell two relatives apart.
    stops = words.any_of(spanish["repeat"]["and"] + spanish["money"]["after_relative"])
    named = re.compile(rf"(?: (?!{stops}(?!\w))\w+){{0,2}}")
    if len({(match["who"], named.match(folded, match.end())[0]) for match in relatives}) > 1:
        return True
    # «300 soles de Carla …»: the amount says whose it is, and it is not the relative, read as a person or not.
    kept = words.any_of(spanish["money"]["deposit_words"])
    if re.compile(rf"\s+(?:{kept}\s+)?(?:del?)\s+(?!{mine})").match(folded, money.end):
        return True
    another = rf"(?<!\w){words.any_of(spanish['money']['another_owner'])}\s+"
    if any(masked[match.end() : match.end() + 1].isupper() for match in re.finditer(another, folded)):
        return True

    def is_the_relative(start: int) -> bool:
        # «mi tía Rosa»: a name right after the relative, on its line, is that person's.
        ends = (match.end() for match in relatives)
        return any(match.start() <= start < match.end() for match in relatives) or any(
            masked[end:start] == " " for end in ends
        )

    return any(_is_counterparty(each) and not is_the_relative(each.start) for each in links)


def _is_counterparty(found: Found) -> bool:
    return found.kind in ("person", "new_person") and found.value["role"] == "counterparty"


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
    follow = read_follow(text, today, known.work_words, refused, message, names)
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
    spanish = words.load()
    held = bool(money) and money.direction == "held"
    unread = _blank(undated, [span for part in parts for span in part.spans])
    links = read_links(undated, known.people, known.projects, known.categories, money is not None, held, unread)
    if held and _owner_unclear(links, masked, money, spanish):
        links = [found for found in links if not _is_counterparty(found)]
    for found in links:
        value = {}
        if found.kind == "person":
            value = {"people": [str(each) for each in found.value["people"]], "role": found.value["role"]}
        elif found.kind in ("new_person", "new_project"):
            value = found.value
        elif found.kind in ("project", "category"):
            value = {found.kind: str(found.value[found.kind])}
        parts.append(Part(found.kind, value, _spans((found.start, found.end))))
    # Only the title keeps those words: the readers above have them hidden all the same.
    folded = words.fold(message)
    date_starts = {start for part in parts if part.kind == "date" for start, _ in part.spans}
    hanging = _hanging(parts, message, masked, spanish)
    asking = _requests(parts, message, masked, spanish, [span for spans in hanging.values() for span in spans])
    bare, kept = [], []
    for index, part in enumerate(parts):
        taken = asking.get(index, part)
        # A part of a request keeps its words whatever the sentence around it needs: the whole piece leaves.
        stays = index not in asking and _in_sentence(part, folded, spanish, date_starts)
        more = replace(taken, spans=taken.spans + hanging.get(index, ()))
        bare.append(more)
        kept.append(replace(part, spans=()) if stays else more)
    return Reading(tuple(kept), title(message, kept), title(message, bare))
