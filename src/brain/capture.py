"""A message turned into an item and its parts (spec-capture.md).

Every operation is a pair: `name` opens the user's transaction and `name_in` works inside one.
"""

import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from psycopg import Connection

from brain import (
    accounts,
    availability,
    capture_store,
    follow_up,
    follow_up_store,
    holidays,
    items,
    ledger,
    lists,
    occurrences,
    outbox_store,
    parse,
    read_about,
    read_dates,
    read_links,
    schedule,
    settings,
    states,
    words,
)
from brain.calendar_store import load_calendar_in, zone_of
from brain.capture_store import Stored
from brain.clock import require_aware
from brain.db.session import as_user, require_user
from brain.errors import BalanceChanged, NotFound, PrivateRefused, Refused, SeveralPeople
from brain.lists import MAX_NAME, check_text
from brain.pacing import Dated
from brain.parse import Known, Part, Reading
from brain.schedule import Calendar

log = logging.getLogger(__name__)

# What a tap picks.
Choice = str | uuid.UUID | int | date | None

# The most characters looked at before a name for the words that say what they are.
_REACH = 60
APPLIED, OFFERED, REMOVED, CONFIRMED = "applied", "offered", "removed", "confirmed"
# What a payment above a balance records: what is left, or a raise of the debt and the whole payment.
ABOVE_REST, ABOVE_RAISE = "rest", "raise"
# What is set after the item exists, in the order it is set: a turn needs the people, a repeat the dates, and the
# money record is refused or not according to the repeat.
_AFTER_CREATE_KINDS = ("repeat", "pace", "on_ignore", "turn", "moment", "money", "wait")
# What the `choice` of a tap names, for the parts where it is an id.
_CHOICE_KINDS = {
    "payment": "item",
    "pay_item": "item",
    "person": "person",
    "new_person": "person",
    "payment_new": "person",
}
# What waits for a tap. An amount is never recorded without one.
_OFFERED_KINDS = ("person", "new_person", "new_project", "trip", "amount", "direction")


@dataclass(frozen=True)
class Captured:
    item_id: uuid.UUID
    new: bool  # False on a repeat of the same source message
    parts: tuple[Stored, ...] = field(repr=False)
    understood: bool  # False when the rules raised or read nothing
    # The kinds that were refused when set, their words left in the title. A repeat of the message has none.
    not_recorded: tuple[str, ...] = ()


@dataclass(frozen=True)
class Proposed:
    """Parts with no new item."""

    parts: tuple[Stored, ...] = field(repr=False)


@dataclass(frozen=True)
class _Deposit:
    """Money offered on an open `held` item. `is_whole_line` when the message says nothing else."""

    item_id: uuid.UUID
    part: Part = field(repr=False)
    is_whole_line: bool


@dataclass(frozen=True)
class Row:
    """A line of an answer: a sum in one currency, an item with no amount, or a person to pick."""

    currency: str | None = None
    amount: Decimal | None = field(repr=False, default=None)
    item_id: uuid.UUID | None = None
    person_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Answer:
    """What a question gets. Nothing is stored."""

    kind: str  # `balance`, `totals`, `no_one` or `which_one`
    person_id: uuid.UUID | None = None
    rows: tuple[Row, ...] = ()


def capture(
    conn: Connection,
    user_id: uuid.UUID,
    at: datetime,
    message: str,
    channel: str,
    message_id: int | str,
    position: int = 0,
    said_at: datetime | None = None,
    *,
    see_private: bool = True,
) -> Captured | Proposed | Answer:
    """Make the item of a message, or answer it when it is about what exists.

    The same channel, message and position give the first result again. Days and times are read from `said_at`,
    for a message handled after it was sent; every write is made `at`. Without `see_private`, private items do not
    exist: none is counted, offered or waited for, no name that only they use is known, and a message that would
    make one raises `PrivateRefused` with nothing written.
    """
    with as_user(conn, user_id):
        return capture_in(conn, user_id, at, message, channel, message_id, position, said_at, see_private=see_private)


def capture_in(
    conn: Connection,
    user_id: uuid.UUID,
    at: datetime,
    message: str,
    channel: str,
    message_id: int | str,
    position: int = 0,
    said_at: datetime | None = None,
    *,
    see_private: bool = True,
) -> Captured | Proposed | Answer:
    require_aware(at)
    said_at = said_at or at
    require_aware(said_at)
    require_user(conn, user_id)
    text = check_text(unicodedata.normalize("NFC", message))
    key = check_text(items.source_key(channel, message_id, position), MAX_NAME)
    # Two deliveries of one message take turns: the second finds what the first saved.
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"capture:{user_id}:{key}"])
    if earlier := _earlier(conn, user_id, key, see_private):
        return earlier
    if not see_private and read_links.is_locked(text):
        raise PrivateRefused
    about = _read_about(text)
    if isinstance(about, read_about.Question):
        return _answer(conn, user_id, about, see_private)
    if about and (proposed := _propose(conn, user_id, at, said_at, key, about, see_private)):
        return proposed

    calendar = load_calendar_in(conn, user_id, at, holidays.load())
    reading, known, failure = _read(conn, user_id, said_at, text, calendar, see_private)
    if not see_private:
        # A date before the lock is blanked, so the lock can start the line only for the parser. With no reading
        # there is no telling what the line is.
        if any(part.kind == "lock" for part in reading.parts) or (failure and read_links.names_lock(text)):
            raise PrivateRefused
        reading = _without_hidden_names(conn, user_id, reading)
    reading = _mark_past_start(reading, said_at.astimezone(calendar.zone))
    # A payment of a debt no open item matches: the message is an item that offers to record it as paid. A `held`
    # or `advance` payment offers nothing, as those never close by themselves.
    unmatched = isinstance(about, read_about.Payment) and about.direction in ("owe", "owed")
    if unmatched:
        # The payment is the one money offer of the reply.
        reading = _without_kinds(reading, "money", "amount", "direction")
    # Asked while the money is still among the parts.
    needed = _needed(reading, text)
    deposit = _deposit(reading, known)
    if deposit and deposit.is_whole_line:
        offered = [(deposit.part, OFFERED)]
        return Proposed(tuple(capture_store.add_in(conn, user_id, at, key, deposit.item_id, offered)))
    if deposit:
        # The line says more than the deposit, so it is kept as an item, which records no money of its own.
        reading = _without_kinds(reading, "money", "amount")
    reading = _save_needed(conn, user_id, reading, needed, see_private)
    if not deposit and needed:
        # Saving may have restored an archived person, whose money is still kept.
        deposit = _deposit(reading, known)
        if deposit:
            reading = _without_kinds(reading, "money", "amount")
    if any(part.kind == "wait" for part in reading.parts):
        follow_up_store.lock_waits(conn, user_id)  # Before any item lock, as `set_wait_in` asks.
    created, kept = _create(conn, user_id, at, key, reading, known, text)
    if not created.new:
        return _earlier(conn, user_id, key, see_private)
    if failure:
        log.warning("the rules failed on item %s: %s", created.item_id, failure)

    followed = _apply_rest(conn, user_id, at, created.item_id, kept, see_private)
    if len(followed) < len(kept):
        # The words of a refused part go back into the title.
        items.edit_in(conn, user_id, created.item_id, at, title=_title(text, followed))
    saved = capture_store.add_in(conn, user_id, at, key, created.item_id, followed)
    if deposit:
        offered = [(deposit.part, OFFERED)]
        saved += capture_store.add_in(conn, user_id, at, key, deposit.item_id, offered, len(saved))
    # Its confirming would take the name, which a hidden one refuses.
    if unmatched and (see_private or not _any_hidden(conn, user_id, _new_name(about.name))):
        offered = [(_new_payment(conn, user_id, about), OFFERED)]
        saved += capture_store.add_in(conn, user_id, at, key, created.item_id, offered, len(saved))
    recorded = {part.kind for part, _ in followed}
    not_recorded = tuple(part.kind for part, _ in kept if part.kind not in recorded)
    return Captured(created.item_id, True, tuple(saved), bool(saved), not_recorded)


def _mark_past_start(reading: Reading, said: datetime) -> Reading:
    """A day to be reminded from that is already past is marked, for the reply to say so."""
    parts = []
    for part in reading.parts:
        if part.kind == "date" and part.value["role"] == "start":
            value = part.value
            last = (
                datetime.fromisoformat(value["at"]).astimezone(said.tzinfo).date()
                if value["at"]
                else date.fromisoformat(value["last"])
            )
            if last < said.date():
                part = Part(part.kind, {**value, "past": True}, part.spans)
        parts.append(part)
    return replace(reading, parts=tuple(parts))


def _without_kinds(reading: Reading, *kinds: str) -> Reading:
    return replace(reading, parts=tuple(part for part in reading.parts if part.kind not in kinds))


def _is_hidden(conn: Connection, user_id: uuid.UUID, kind: str, name: str) -> bool:
    """Whether the name is taken by entries of the kind that only private items use."""
    if len(name) > MAX_NAME or lists.named_in(conn, user_id, kind, name, see_private=False):
        return False
    return bool(lists.named_in(conn, user_id, kind, name))


def _without_hidden_names(conn: Connection, user_id: uuid.UUID, reading: Reading) -> Reading:
    """No hidden name is offered as a new person or project: its words stay in the title."""

    def hidden(part: Part) -> bool:
        if part.kind == "new_project":
            return _is_hidden(conn, user_id, "project", part.value["name"])
        return part.kind == "new_person" and _any_hidden(conn, user_id, part.value)

    kept = tuple(part for part in reading.parts if not hidden(part))
    return replace(reading, parts=kept)


def _any_hidden(conn: Connection, user_id: uuid.UUID, person: dict) -> bool:
    """Whether the new person's name, or a word they would be saved with, is a hidden one."""
    return any(_is_hidden(conn, user_id, "person", each) for each in (person["name"], *person.get("words", ())))


def _needed(reading: Reading, text: str) -> list[Part]:
    """The new people the item cannot do without: its turn partner, and the one person its money is with."""
    found = {part.kind: part for part in reading.parts}
    people = [part for part in reading.parts if part.kind in ("person", "new_person")]
    counterparties = sum(part.value["role"] == "counterparty" for part in people)
    cities = {words.fold(city) for city in words.load()["about"]["cities"]}
    needed = []
    for part in people:
        if part.kind != "new_person":
            continue
        role = part.value["role"]
        if role == "with" and "turn" in found:
            turn_name = words.fold(found["turn"].value["name"])
            if any(words.fold(each).split()[0] == turn_name for each in _said_as(part.value)):
                needed.append(part)
        elif (
            role == "counterparty"
            and "money" in found
            and counterparties == 1
            and words.fold(part.value["name"]) not in cities
            and _tied_to_money(part, reading, text)
        ):
            needed.append(part)
    return needed


def _said_as(person: dict) -> list[str]:
    """The words the message may have called a new person by."""
    return [person["name"], *person.get("words", ())]


def _tied_to_money(person: Part, reading: Reading, text: str) -> bool:
    """Whether the name is clearly who the money is with: right against the money words, and alone.

    A message can be long and name someone thousands of times: each look around a name is a bounded one.
    """
    spanish = words.load()
    rules, money_words = spanish["person"], spanish["money"]
    found = {part.kind: part for part in reading.parts}
    masked = words.mask(text)
    folded = words.fold(masked)
    one_owes = [each for each in money_words["owed"] if each not in money_words["owed_by_several"]]
    debt = words.any_of(one_owes)
    adverb = words.any_of(rules["adverbs"])
    mine = words.any_of(rules["possessive"])
    kin = words.any_of(rules["kin"])
    # «de Navidad» names no one, so money kept says a person only with «mi».
    if found["money"].value["direction"] == "held":
        # «de mi CTS» names no one, so it takes a relative: before the name, or as the name itself.
        said = " ".join(map(words.fold, _said_as(person.value)))
        relative = f"{kin} " if not set(said.split()) & set(words.folded_keys(rules["kin"])) else f"(?:{kin} )?"
        lead_in = rf"{words.any_of(rules['kept_from'])} {mine} {relative}"
    else:
        lead_in = rf"{words.any_of(rules['paid_to'])} (?:{mine} (?:{kin} )?)?"
    said_before = re.compile(rf"(?<!\w){lead_in}$")
    debt_after = re.compile(rf"\s+(?:{adverb}\s+)?{debt}(?!\w)")
    debt_before = re.compile(rf"(?<!\w){debt}\s+$")
    owe = words.any_of(money_words["owe"] + money_words["owe_with_currency"])
    owe_after = re.compile(rf"\s+{words.any_of(money_words['before_owe'])}\s+{owe}(?!\w)")
    anchors = _money_anchors(folded, found.get("amount"))
    clear = False
    for match in re.finditer(rf"(?<!\w){words.any_of(_said_as(person.value))}(?!\w)", folded):
        start, end = match.span()
        if _shares(rules, spanish["date"], masked, folded, start, end):
            return False
        reach = max(0, start - _REACH)
        lead = said_before.search(folded, reach, start)
        attached = lead and (reach + len(folded[reach : lead.start()].rstrip(" ")) in anchors)
        first_said = lead and owe_after.match(folded, end)
        clear = clear or bool(
            attached or first_said or debt_after.match(folded, end) or debt_before.search(folded, reach, start)
        )
    return clear


def _money_anchors(folded: str, amount: Part | None) -> set[int]:
    """Where the mentions of the amount and the money verbs end."""
    spanish = words.load()
    money_words = spanish["money"]
    listed = ("owe", "owe_with_currency", "owed", "held", "held_of", "advance")
    verb = re.compile(rf"(?<!\w){words.any_of([each for key in listed for each in money_words[key]])}(?!\w)")
    ends = {match.end() for match in verb.finditer(folded)}
    article = words.any_of(money_words["noun_articles"])
    noun = re.compile(rf"\s+(?:{article}\s+)?{words.any_of(money_words['nouns'])}(?!\w)")
    ends |= {said.end() for end in ends if (said := noun.match(folded, end))}
    for match in re.finditer(words.amount_pattern(spanish), folded):
        if amount and words.amount_of(match, spanish)[0] == Decimal(amount.value["amount"]):
            ends.add(match.end())
    return ends


def _shares(spanish: dict, dates: dict, masked: str, folded: str, start: int, end: int) -> bool:
    """Whether someone else is joined to the name: «Nora, Raul», «a Nora y a su hermana», «Nora/Paco»."""
    owner = rf"{words.any_of(spanish['possessive'] + spanish['their'])} "
    relative = rf"{words.any_of(spanish['kin'])}(?!\w)"
    article = words.any_of(spanish["articles"])
    lead_up = (
        rf"(?:{words.any_of(spanish['adverbs'])} )?(?:{words.any_of(spanish['joined_to'])} )?(?:{article} )?"
        rf"(?:(?P<title>{words.any_of(spanish['titles'])}) )?"
    )
    unnamed = rf"{words.any_of(spanish['unnamed'])}(?!\w)"

    def any_joiner(listed: list[str]) -> str:
        # A symbol needs no spaces around it («Nora/Paco»), a word does.
        return "|".join(
            rf"(?<!\w){words.any_of([each])}(?!\w)" if each[0].isalnum() else re.escape(each) for each in listed
        )

    joiner = any_joiner(spanish["joiners"])
    adjacent = any_joiner(spanish["joiners"] + spanish["beside"])
    low, high = max(0, start - _REACH), min(len(folded), end + _REACH)
    weekdays = {words.fold(each) for each in dates["weekdays"]}
    date_words = {word for each in (*dates["relative"], *dates["articles"]) for word in words.fold(each).split()}

    paying = rf"(?:{owner})?{words.any_of(spanish['paid_with'])}(?!\w)"

    def is_someone(at: int) -> bool:
        if re.compile(paying).match(folded, at):
            return False
        if re.compile(rf"{owner}|{relative}|{unnamed}").match(folded, at):
            return True
        if not masked[at : at + 1].isupper():
            return False
        word = re.compile(r"\w*").match(folded, at)[0]
        # «el Lunes» is a day; «y Domingo» may be who else is owed.
        is_day = word in weekdays and re.compile(rf"(?<!\w){article} $").search(folded, low, at)
        return word not in date_words and not is_day

    def only_opens(at: int) -> bool:
        """Whether nothing but an opener or a date is said from the sentence's start to `at`: «Ayer», «El lunes»."""
        marks = [mark.end() for mark in re.compile(r"[.!?;:\n]").finditer(folded, low, at)]
        if low and not marks:
            return False
        listed = [each for key in ("not_names", "adverbs", "sentence_openers") for each in spanish[key]]
        # Not the months: «Julio, Nora me debe» may be two who owe.
        listed += [*dates["weekdays"], *dates["relative"], *dates["articles"]]
        opening = {word for each in listed for word in words.fold(each).split()}
        said = re.findall(r"\w+", folded[max([low, *marks]) : at])
        return all(word in opening for word in said)

    after = re.compile(rf"\s*(?:,|(?<!\w)[ye](?!\w)|{adjacent})\s*{lead_up}").match(folded, end)
    if after and (after["title"] or is_someone(after.end())):
        return True
    joined = rf"(?<!\w)(?P<other>(?:{owner})?\w+)\s*(?:,|\s[ye]\s|{adjacent})\s*{lead_up}(?:{owner})?$"
    before = re.compile(joined).search(folded, low, start)
    if before and is_someone(before.start("other")) and not only_opens(before.end("other")):
        return True
    # Further off in the sentence: «me debe Nora 70 soles y Raul 30 soles». Not the comma: «Ayer, Nora».
    first = max([low, *(mark.end() for mark in re.compile(r"[.!?;\n]").finditer(folded, low, start))])
    stop = re.compile(r"[.!?;\n]").search(folded, end, high)
    sentence_end = stop.start() if stop else high
    further = re.compile(rf"(?:(?<!\w)[ye] |(?:{joiner})\s*){lead_up}")
    return any(each["title"] or is_someone(each.end()) for each in further.finditer(folded, first, sentence_end))


def _save_needed(
    conn: Connection, user_id: uuid.UUID, reading: Reading, needed: list[Part], see_private: bool
) -> Reading:
    """The reading with the needed people saved, each now a person the item is made with."""
    if not needed:
        return reading
    # Before the lock of the waits, and held while the names are checked and added.
    lists.take_turns_adding(conn, user_id)
    parts = []
    for part in reading.parts:
        if part in needed:
            part = _saved_person(conn, user_id, part, see_private)
        if part:
            parts.append(part)
    return replace(reading, parts=tuple(parts))


def _saved_person(conn: Connection, user_id: uuid.UUID, part: Part, see_private: bool) -> Part | None:
    """The new person as saved. Still offered when the name is several people's; None when it may not be seen."""
    name = part.value["name"]
    if len(name) > MAX_NAME:
        return part
    # Asked again under the lock: an item made since may have hidden the name.
    if not see_private and _any_hidden(conn, user_id, part.value):
        return None
    known_before = lists.named_in(conn, user_id, "person", name, see_private=see_private)
    archived = {each.id for each in lists.entries_in(conn, user_id, "person", archived=True) if each.archived_at}
    try:
        also = part.value.get("words", ())
        person_id = lists.take_in(conn, user_id, "person", name, see_private=see_private, words=also)
    except SeveralPeople:
        return part
    done = {"made": not known_before, "restored": person_id in archived}
    return Part("person", {"people": [str(person_id)], "role": part.value["role"], **done}, part.spans)


def _saved_as(name: str) -> tuple[str, list[str]]:
    """The name a person said is saved under, and their other words: «madre» is «Mamá»."""
    saved = words.folded_keys(words.load()["person"]["kin"]).get(words.fold(name))
    return (saved["name"], saved.get("also", [])) if saved else (name, [])


def _new_name(said: str) -> dict:
    """The names a payment to someone new would go by: the one said, and those it is saved with."""
    name, also = _saved_as(said)
    return {"name": name, "words": [said, *also]}


def _new_payment(conn: Connection, user_id: uuid.UUID, payment: read_about.Payment) -> Part:
    # The currency is settled now, so that a tap writes the one that was shown.
    currency = payment.currency or settings.registry.value(conn, user_id, "default_currency")
    name, also = _saved_as(payment.name)
    value = {"amount": str(payment.amount), "direction": payment.direction, "currency": currency, "name": name}
    return Part("payment_new", {**value, "words": also} if also else value)


def _earlier(conn: Connection, user_id: uuid.UUID, key: str, see_private: bool) -> Captured | Proposed | None:
    """What this message already made, if anything.

    Without `see_private`, `NotFound` when the item it made is private, or when it made none and nothing of it is left.
    """
    parts = capture_store.parts_in(conn, user_id, key)
    shown = parts if see_private else capture_store.visible_parts_in(conn, user_id, parts)
    query = "SELECT id FROM item WHERE user_id = %s AND source_key = %s"
    if row := conn.execute(query, [user_id, key]).fetchone():
        states.require_visible_in(conn, user_id, row[0], see_private)
        return Captured(row[0], False, tuple(shown), bool(parts))
    if parts and not shown:
        raise NotFound
    return Proposed(tuple(shown)) if parts else None


def _read(
    conn: Connection, user_id: uuid.UUID, at: datetime, text: str, calendar: Calendar, see_private: bool
) -> tuple[Reading, Known, str | None]:
    """The reading of the message and what was known, or empty ones and the type of what was raised."""
    try:
        # A savepoint, so a failed query leaves the transaction usable for the item.
        with conn.transaction():
            known = capture_store.known_in(conn, user_id, see_private=see_private)
            return parse.read(text, at, calendar.zone, known, calendar.is_asleep), known, None
    except Exception as error:  # Whatever a rule raises, the message must not be lost.
        return Reading((), text, text), Known(), type(error).__name__


def _read_about(text: str) -> read_about.About | None:
    try:
        return read_about.read(text)
    except Exception as error:  # Whatever a rule raises, the message must not be lost.
        log.warning("the rules about what exists failed: %s", type(error).__name__)
        return None


def _answer(conn: Connection, user_id: uuid.UUID, question: read_about.Question, see_private: bool) -> Answer:
    person_id = None
    if question.name:
        found = _people_named(conn, user_id, question.name, see_private)
        if not found:
            return Answer("no_one")
        if len(found) > 1:
            return Answer("which_one", rows=tuple(Row(person_id=each) for each in found))
        [person_id] = found
    totals = ledger.totals_in(conn, user_id, person_id, see_private=see_private)
    rows = [Row(code, amount) for (way, code), amount in sorted(totals.sums.items()) if way == question.direction]
    for item_id in totals.missing:
        balance = ledger.balance_in(conn, user_id, item_id)
        if balance.direction == question.direction:
            rows.append(Row(balance.currency, item_id=item_id))
    return Answer("balance" if person_id else "totals", person_id, tuple(rows))


def _people_named(conn: Connection, user_id: uuid.UUID, name: str, see_private: bool) -> list[uuid.UUID]:
    """The people of that name. One too long to be stored is no one's."""
    if len(name) > MAX_NAME:
        return []
    found = lists.match_in(conn, user_id, "person", name, see_private=see_private)
    for other in [] if found else words.called([name])[1:]:
        found += [
            each
            for each in lists.match_in(conn, user_id, "person", other, see_private=see_private)
            if each not in found
        ]
    return found


def _propose(
    conn: Connection,
    user_id: uuid.UUID,
    at: datetime,
    said_at: datetime,
    key: str,
    about: read_about.About,
    see_private: bool,
) -> Proposed | None:
    """What a message that makes no item asks to do, or None when it turns out to be an item."""
    if isinstance(about, read_about.Payment):
        return _offer_payment(conn, user_id, at, key, about, see_private)
    if isinstance(about, read_about.Zone):
        return _proposed(conn, user_id, at, key, Part("timezone", {"zone": about.zone}), OFFERED)
    calendar = load_calendar_in(conn, user_id, at, holidays.load())
    if isinstance(about, read_about.Week):
        return _offer_week(conn, user_id, at, key, about, calendar)
    return _day_off(conn, user_id, at, said_at, key, about, calendar)


def _proposed(conn: Connection, user_id: uuid.UUID, at: datetime, key: str, part: Part, status: str) -> Proposed:
    return Proposed(tuple(capture_store.add_in(conn, user_id, at, key, None, [(part, status)])))


def _offer_week(
    conn: Connection, user_id: uuid.UUID, at: datetime, key: str, week: read_about.Week, calendar: Calendar
) -> Proposed:
    """The new hours on the days worked now."""
    blocks = [block for block in calendar.blocks if block.kind == "work"]
    blocks = blocks or [block for block in schedule.PRESET if block.kind == "work"]
    value = {
        "starts": week.starts.isoformat("minutes"),
        "ends": week.ends.isoformat("minutes"),
        "weekdays": sorted(day for block in blocks for day in block.weekdays),
    }
    return _proposed(conn, user_id, at, key, Part("week", value), OFFERED)


def _day_off(
    conn: Connection,
    user_id: uuid.UUID,
    at: datetime,
    said_at: datetime,
    key: str,
    day_off: read_about.DayOff,
    calendar: Calendar,
) -> Proposed | None:
    """Today is taken off at once; other days are offered."""
    if day_off.days is None:
        today = said_at.astimezone(calendar.zone).date()
        added = availability.add_day_in(conn, user_id, at, "off", today)
        value = {"first": today.isoformat(), "last": today.isoformat()}
        if added.new:  # Only what this message added can be removed with it.
            value["id"] = str(added.id)
        return _proposed(conn, user_id, at, key, Part("day_off", value), APPLIED)
    try:
        found = read_dates.dates(day_off.days, said_at, calendar.zone, calendar.is_asleep)
    except Exception as error:  # Whatever a rule raises, the message must not be lost.
        log.warning("the date rules failed: %s", type(error).__name__)
        return None
    days = found.get("on")
    # Every word must be the date: «vacaciones con Ana» is an item.
    if not days or len(found) > 1 or (days.start, days.end) != (0, len(day_off.days)):
        return None
    value = {"first": days.first.isoformat(), "last": days.last.isoformat()}
    return _proposed(conn, user_id, at, key, Part("day_off", value), OFFERED)


def _offer_payment(
    conn: Connection, user_id: uuid.UUID, at: datetime, key: str, payment: read_about.Payment, see_private: bool
) -> Proposed | None:
    """The payment on the open items it may be for, or None when there is none: then the message is an item."""
    offered = [
        {"item_id": str(item_id), "currency": ledger.balance_in(conn, user_id, item_id).currency}
        for person_id in _people_named(conn, user_id, payment.name, see_private)
        for item_id in ledger.open_with_in(
            conn, user_id, person_id, payment.direction, payment.currency, see_private=see_private
        )
    ]
    if not offered:
        return None
    value = {"amount": str(payment.amount), "direction": payment.direction, "items": offered}
    part = Part("payment", value)
    return _proposed(conn, user_id, at, key, part, OFFERED)


def _deposit(reading: Reading, known: Known) -> _Deposit | None:
    """The open `held` item that money kept for its person goes to, and what is offered on it."""
    found = {part.kind: part for part in reading.parts}
    money, amount = found.get("money"), found.get("amount")
    if not (money and amount and money.value["direction"] == "held"):
        return None
    keepers = [
        part.value["people"] for part in reading.parts if part.kind == "person" and part.value["role"] == "counterparty"
    ]
    if len(keepers) != 1 or len(keepers[0]) != 1:
        return None
    for item_id, person_id, currency in known.held:
        if (str(person_id), currency) == (keepers[0][0], amount.value["currency"]):
            # No spans: the words of a deposit are never taken out of a title.
            part = Part("deposit", {**amount.value, "direction": "held"})
            return _Deposit(item_id, part, _says_only_the_deposit(reading, known, keepers[0][0]))
    return None


def _says_only_the_deposit(reading: Reading, known: Known, keeper_id: str) -> bool:
    """Whether there is nothing to keep beyond the money, who it is for and the category."""
    people = [part for part in reading.parts if part.kind in ("person", "new_person")]
    others = {part.kind for part in reading.parts} - {"money", "amount", "category", "person"}
    if others or len(people) != 1:
        return False
    names = [name for person_id, listed in known.people if str(person_id) == keeper_id for name in listed]
    allowed = words.load()["money"]["deposit_words"] + words.called(names)
    return set(re.findall(r"\w+", words.fold(reading.bare))) <= set(re.findall(r"\w+", words.fold(" ".join(allowed))))


def _create(
    conn: Connection, user_id: uuid.UUID, at: datetime, key: str, reading: Reading, known: Known, text: str
) -> tuple[items.Created, list[tuple[Part, str]]]:
    """Create the item with what `items` takes itself. Return it and the parts to keep, with their status."""
    kept: list[tuple[Part, str]] = []
    dates, people, fields = {}, [], {}
    for part in reading.parts:
        status = APPLIED
        if part.kind == "date":
            dates[part.value["role"]] = _date_value(part.value)
        elif part.kind == "person" and len(part.value["people"]) == 1:
            people.append((uuid.UUID(part.value["people"][0]), part.value["role"]))
        elif part.kind in _OFFERED_KINDS:
            status = OFFERED
        elif part.kind == "wait" and len(known.pay_items) == 1:
            part = Part("wait", {**part.value, "item_id": str(known.pay_items[0])}, part.spans)
        elif part.kind == "wait":
            # None or several pay items: the reply offers to make one or to pick.
            part, status = Part("pay_item", {}, part.spans), OFFERED
        elif part.kind == "category":
            fields["category_id"] = uuid.UUID(part.value["category"])
        elif part.kind == "project":
            fields["project_id"] = uuid.UUID(part.value["project"])
        elif part.kind == "urgent":
            fields["urgent"] = True
        elif part.kind == "lock":
            fields["is_private"] = True
        kept.append((part, status))
    created = items.create_in(
        conn,
        user_id,
        at,
        _title(text, kept),
        source_text=text,
        source_key=key,
        dates=dates,
        people=people,
        **fields,
    )
    return created, kept


def _title(text: str, kept: list[tuple[Part, str]]) -> str:
    return parse.title(text, [part for part, _ in kept])


def _date_value(value: dict) -> items.Day | items.At:
    if value["at"]:
        return items.At(datetime.fromisoformat(value["at"]))
    return items.Day(date.fromisoformat(value["first"]), date.fromisoformat(value["last"]))


def _apply_rest(
    conn: Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    kept: list[tuple[Part, str]],
    see_private: bool,
) -> list[tuple[Part, str]]:
    """Set what needs the item to exist, and drop the parts that were refused."""
    refused, done = [], {}
    rest = [part for part, status in kept if status == APPLIED and part.kind in _AFTER_CREATE_KINDS]
    for part in sorted(rest, key=lambda each: _AFTER_CREATE_KINDS.index(each.kind)):
        try:
            # A savepoint of its own: a refused part is undone alone.
            with conn.transaction():
                done[part.kind] = _apply(conn, user_id, at, item_id, part, see_private)
        except ValueError:
            refused.append(part)
    # With no record there is nothing to offer the amount for.
    without_money = any(part.kind == "money" for part in refused)
    return [
        (done.get(part.kind, part), status)
        for part, status in kept
        if part not in refused and not (without_money and part.kind == "amount")
    ]


def _apply(
    conn: Connection, user_id: uuid.UUID, at: datetime, item_id: uuid.UUID, part: Part, see_private: bool
) -> Part:
    """Set what the part says, and return the part as it is to be saved."""
    value = part.value
    if part.kind == "repeat":
        return _apply_repeat(conn, user_id, at, item_id, part)
    if part.kind == "pace":
        follow_up.set_pace_in(conn, user_id, item_id, at, value["every"], value["unit"])
    elif part.kind == "on_ignore":
        follow_up.set_on_ignore_in(conn, user_id, item_id, at, value["on_ignore"])
    elif part.kind == "turn":
        anchor = date.fromisoformat(value["anchor"])
        follow_up.set_turn_in(conn, user_id, item_id, at, value["days"], anchor)
    elif part.kind == "money":
        ledger.set_money_in(conn, user_id, item_id, at, value["direction"], value["currency"])
    elif part.kind == "wait":
        _set_wait(conn, user_id, at, item_id, uuid.UUID(value["item_id"]), see_private)
    else:
        availability.set_moment_in(conn, user_id, at, item_id, value["moment"])
    return part


def _set_wait(
    conn: Connection, user_id: uuid.UUID, at: datetime, item_id: uuid.UUID, awaited_id: uuid.UUID, see_private: bool
) -> None:
    """The caller holds the waits lock. An awaited item made private since it was read is refused."""
    if not see_private:
        states.lock_items(conn, user_id, {item_id, awaited_id})
        try:
            states.require_visible_in(conn, user_id, awaited_id, see_private)
        except NotFound as error:
            raise ValueError("there is no such item to wait for") from error
    follow_up.set_wait_in(conn, user_id, item_id, at, awaited_id)


def _apply_repeat(conn: Connection, user_id: uuid.UUID, at: datetime, item_id: uuid.UUID, part: Part) -> Part:
    """Set the repeat. The part keeps the dates it changed, as they were and as it left them."""
    value = part.value
    before = occurrences.dates_of(conn, user_id, item_id)
    follow_up.set_repeat_in(
        conn, user_id, item_id, at, value["every"], value["unit"], value["repeat_from"], value["up_to"]
    )
    made = occurrences.dates_of(conn, user_id, item_id)
    changed = [role for role in items.DATE_ROLES if before.get(role) != made.get(role)]
    dates = {
        "before": {role: _date_json(before.get(role)) for role in changed},
        "made": {role: _date_json(made.get(role)) for role in changed},
    }
    return Part(part.kind, {**value, **dates}, part.spans)


def _date_json(dated: Dated | None) -> dict | None:
    """A stored date in the shape of a `date` part's value."""
    if not dated:
        return None
    first, last = dated.first_day, dated.last_day
    at = dated.at and dated.at.isoformat()
    return {"first": first and first.isoformat(), "last": last and last.isoformat(), "at": at}


def remove_part(
    conn: Connection, user_id: uuid.UUID, part_id: uuid.UUID, at: datetime, *, see_private: bool = True
) -> Stored:
    """Undo one part and put its words back in the title. It returns the part: its status says whether it was.

    Without `see_private`, a part on a private item is `NotFound`, and a lock is never removed: `PrivateRefused`.
    """
    with as_user(conn, user_id):
        return remove_part_in(conn, user_id, part_id, at, see_private=see_private)


def remove_part_in(
    conn: Connection, user_id: uuid.UUID, part_id: uuid.UUID, at: datetime, *, see_private: bool = True
) -> Stored:
    require_aware(at)
    require_user(conn, user_id)
    part, parts = _locked(conn, user_id, part_id)
    if part.status not in (APPLIED, OFFERED):
        return _shown(conn, user_id, part, see_private)
    if part.value.get("made") or part.value.get("restored"):
        # Before the item's lock, as a capture that may add the same person takes it.
        lists.take_turns_adding(conn, user_id)
    if part.kind == "wait":
        follow_up_store.lock_waits(conn, user_id)
    if part.item_id:
        states.lock_item(conn, user_id, part.item_id)
    # Asked after the item's lock, and before the removal: it may end the last public use of what the part names.
    shown = _shown(conn, user_id, part, see_private)
    if part.kind == "lock" and not see_private:
        raise PrivateRefused
    try:
        with conn.transaction():
            gone = _undo(conn, user_id, at, part, parts) if part.status == APPLIED else [part]
    except ValueError:
        # Changed since, or the module refuses: nothing is undone.
        return shown
    # An amount waits for its record or its direction: without them it cannot be confirmed.
    if part.kind in ("money", "direction"):
        gone += [each for each in parts if each.kind == "amount" and each.status == OFFERED]
    for each in gone:
        capture_store.set_status_in(conn, user_id, each.id, REMOVED)
    if part.item_id:
        _retitle(conn, user_id, at, part, parts, {each.id for each in gone})
        # Last, as `outbox` rows are locked last.
        outbox_store.mark_stale(conn, user_id, [part.item_id], at)
    return replace(shown, status=capture_store.part_in(conn, user_id, part_id).status)


def _shown(conn: Connection, user_id: uuid.UUID, part: Stored, see_private: bool) -> Stored:
    """The part as the caller may get it. Without `see_private`, `NotFound` when nothing of it is left to see."""
    if see_private:
        return part
    if shown := capture_store.visible_parts_in(conn, user_id, [part]):
        return shown[0]
    raise NotFound


def _locked(conn: Connection, user_id: uuid.UUID, part_id: uuid.UUID) -> tuple[Stored, list[Stored]]:
    """The part, and every part of its message locked in order, so that two taps on one message take turns."""
    key = capture_store.part_in(conn, user_id, part_id).source_key
    parts = capture_store.parts_in(conn, user_id, key, lock=True)
    return next(each for each in parts if each.id == part_id), parts


def confirm_part(
    conn: Connection,
    user_id: uuid.UUID,
    part_id: uuid.UUID,
    at: datetime,
    choice: Choice = None,
    above: str | None = None,
    seen: int | None = None,
    *,
    see_private: bool = True,
) -> Stored:
    """Apply an offered part, or swap an applied time for its other one.

    `choice` is what the tap picked: a currency, a direction, an item, a person, a day of the month or the day of
    return from a trip. For a swap it is the time wanted, as `HHMM` in the user's zone; with none it toggles.

    `above` is for a payment above the balance of the item chosen: `ABOVE_REST` records what is left and `ABOVE_RAISE`
    raises the debt first. `seen` is the revision of the entries the user was shown; a choice made of any other is
    refused with `BalanceChanged`.

    A refusal is raised as the module that refuses raises it, and the part stays offered. Without `see_private`,
    `NotFound` when the part's item or the one chosen is private.
    """
    with as_user(conn, user_id):
        return confirm_part_in(conn, user_id, part_id, at, choice, above, seen, see_private=see_private)


def confirm_part_in(
    conn: Connection,
    user_id: uuid.UUID,
    part_id: uuid.UUID,
    at: datetime,
    choice: Choice = None,
    above: str | None = None,
    seen: int | None = None,
    *,
    see_private: bool = True,
    toggles: bool = True,
) -> Stored:
    """`confirm_part` inside a transaction. Without `toggles` the caller has no screen: a swap of a time says which one
    with `choice`, and a `choice` that was not offered is refused.
    """
    require_aware(at)
    require_user(conn, user_id)
    part, _ = _locked(conn, user_id, part_id)
    # shortcut: no item lock here, as the locks for adding and for waits come first. Each confirm asks again after
    # it locks its item.
    shown = _shown(conn, user_id, part, see_private)
    if part.kind == "date" and part.status == APPLIED and part.value["other"]:
        if choice is None and not toggles:
            raise ValueError("say which of the two times")
        if choice is not None and choice not in _clocks(conn, user_id, part):
            raise ValueError("not one of the two times")
        swapped = _swap_time(conn, user_id, at, part, choice, see_private)
        # The bot redraws from the item; one who does not toggle would take the answer for a swap.
        if swapped is None and not toggles:
            raise Refused("changed")
        if swapped:
            outbox_store.mark_stale(conn, user_id, [part.item_id], at)
        return shown
    if part.status != OFFERED:
        return shown
    confirm = _CONFIRM.get(part.kind)
    if not confirm:
        raise ValueError("this part is not confirmed with a tap")
    if choice is not None and part.kind in _NO_CHOICE:
        raise ValueError("this part takes no choice")
    if not see_private:
        _require_visible_choice(conn, user_id, part.kind, choice)
    if choice is not None and not toggles:
        _require_offered_choice(conn, user_id, part, choice, see_private)
    with states.hiding_holder(conn, user_id, see_private), conn.transaction():
        if above is None:
            chosen = confirm(conn, user_id, at, part, choice, see_private)
        else:
            chosen = _confirm_above(conn, user_id, at, part, choice, above, seen, see_private)
    capture_store.set_status_in(conn, user_id, part.id, CONFIRMED)
    # Last, as `outbox` rows are locked last.
    outbox_store.mark_stale(conn, user_id, {part.item_id, chosen} - {None}, at)
    return _shown(conn, user_id, capture_store.part_in(conn, user_id, part.id), see_private)


def _require_visible_choice(conn: Connection, user_id: uuid.UUID, kind: str, choice: Choice) -> None:
    """`NotFound` for an id the caller cannot see, so that it does not learn whether it was offered."""
    named = _CHOICE_KINDS.get(kind)
    # A day of the month is not an id.
    if not named or not isinstance(choice, str | uuid.UUID):
        return
    chosen_id = uuid.UUID(str(choice))
    if named == "item":
        states.require_visible_in(conn, user_id, chosen_id, False)
    else:
        lists.require_visible_entry_in(conn, user_id, named, chosen_id)


def _require_offered_choice(
    conn: Connection, user_id: uuid.UUID, part: Stored, choice: Choice, see_private: bool
) -> None:
    """`ValueError` for a `choice` the confirm would drop or take although the bot never offers it."""
    if part.kind in ("payment_new", "new_person"):
        lists.take_turns_adding(conn, user_id)
        found = lists.named_in(conn, user_id, "person", part.value["name"], see_private=see_private)
        # Of several people, `take_in` asks which.
        if len(found) <= 1 and str(choice) not in map(str, found):
            raise ValueError("not the person named")
    elif part.kind == "pay_item" and type(choice) is not int:
        pay_items = capture_store.known_in(conn, user_id, see_private=see_private).pay_items
        if str(choice) not in map(str, pay_items):
            raise ValueError("not one of the pay items")


def _lock_shown(conn: Connection, user_id: uuid.UUID, item_id: uuid.UUID, see_private: bool) -> None:
    states.lock_item(conn, user_id, item_id)
    states.require_visible_in(conn, user_id, item_id, see_private)


def entry_key(part_id: uuid.UUID) -> str:
    """The request key of the ledger entry a confirm of the part writes."""
    return f"capture:{part_id}"


def _record(
    conn: Connection,
    user_id: uuid.UUID,
    at: datetime,
    part: Stored,
    item_id: uuid.UUID,
    entry_type: str,
    currency: str | None = None,
) -> None:
    """Write the part's amount in the ledger, once however often it is asked."""
    amount = Decimal(part.value["amount"])
    ledger.record_in(conn, user_id, item_id, at, entry_type, amount, entry_key(part.id), currency)


def _require_direction(conn: Connection, user_id: uuid.UUID, item_id: uuid.UUID, direction: str) -> None:
    """An offer is for money that goes one way: refuse it once the record says another."""
    if _row(conn, user_id, item_id, "money", "direction") != (direction,):
        raise ValueError("the record changed since the offer")


def _confirm_amount(
    conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored, currency: str | None, see_private: bool
) -> None:
    _lock_shown(conn, user_id, part.item_id, see_private)
    if currency is not None:
        record = _row(conn, user_id, part.item_id, "money", "direction, agreed_total")
        _require(record is not None)
        direction, agreed_total = record
        ledger.set_money_in(conn, user_id, part.item_id, at, direction, currency, agreed_total)
    # No currency: the record's, which may have changed since.
    _record(conn, user_id, at, part, part.item_id, "principal")


def _confirm_direction(
    conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored, direction: str | None, see_private: bool
) -> None:
    _lock_shown(conn, user_id, part.item_id, see_private)
    # The ledger takes a record on a dropped item, and the amount could then never be recorded.
    if _row(conn, user_id, part.item_id, "item", "state") == ("dropped",):
        raise ValueError("the item is dropped")
    if _row(conn, user_id, part.item_id, "money", "direction"):
        raise ValueError("the item has a record made since")
    ledger.set_money_in(conn, user_id, part.item_id, at, direction, part.value["currency"])


def _confirm_deposit(
    conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored, choice: None, see_private: bool
) -> None:
    _lock_shown(conn, user_id, part.item_id, see_private)
    _require_direction(conn, user_id, part.item_id, part.value["direction"])
    # The currency that was shown: a record that changed since refuses it.
    _record(conn, user_id, at, part, part.item_id, "principal", part.value["currency"])


def _offered_item(
    conn: Connection, user_id: uuid.UUID, part: Stored, choice: str | uuid.UUID | None, see_private: bool
) -> tuple[uuid.UUID, str]:
    """The item of a payment that `choice` names, and its currency when it was offered. With no choice, the only one
    the caller was shown.
    """
    offered = {each["item_id"]: each["currency"] for each in part.value["items"]}
    shown = _shown(conn, user_id, part, see_private).value["items"]
    if choice is None and len(shown) == 1:
        choice = shown[0]["item_id"]
    if str(choice) not in offered:
        raise ValueError("pick one of the items offered")
    item_id = uuid.UUID(str(choice))
    states.require_visible_in(conn, user_id, item_id, see_private)
    return item_id, offered[str(choice)]


def _confirm_payment(
    conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored, choice: str | uuid.UUID | None, see_private: bool
) -> uuid.UUID:
    """The part offers the open items the payment may be for, and `choice` names one."""
    item_id, currency = _offered_item(conn, user_id, part, choice, see_private)
    _lock_shown(conn, user_id, item_id, see_private)
    _require_direction(conn, user_id, item_id, part.value["direction"])
    repeats = occurrences.occurrence_of(conn, user_id, item_id)
    entry_type = "occurrence_payment" if repeats else "repayment"
    _record(conn, user_id, at, part, item_id, entry_type, currency)
    return item_id


def _confirm_payment_new(
    conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored, choice: str | uuid.UUID | None, see_private: bool
) -> None:
    """Record a debt to the person named and its payment, which closes the item. Several people: `choice` says which."""
    value, item_id = part.value, part.item_id
    # It takes the lock for adding, which comes before any item lock.
    also = value.get("words", ())
    person_id = lists.take_in(conn, user_id, "person", value["name"], choice, see_private=see_private, words=also)
    _lock_shown(conn, user_id, item_id, see_private)
    if _row(conn, user_id, item_id, "item", "state") != ("open",):
        raise ValueError("the item is not open")
    # `set_money_in` would overwrite a record made since, and takes a repeating item.
    if _row(conn, user_id, item_id, "money", "direction"):
        raise ValueError("the item has a record made since")
    if occurrences.occurrence_of(conn, user_id, item_id):
        raise ValueError("a repeating item takes no payment of this kind")
    items.add_person_in(conn, user_id, item_id, at, person_id, "counterparty")
    ledger.set_money_in(conn, user_id, item_id, at, value["direction"], value["currency"])
    amount = Decimal(value["amount"])
    ledger.record_in(conn, user_id, item_id, at, "principal", amount, f"{entry_key(part.id)}:principal")
    _record(conn, user_id, at, part, item_id, "repayment")
    _settle_person_offers(conn, user_id, part.source_key, value["name"], person_id)


def _settle_person_offers(conn: Connection, user_id: uuid.UUID, key: str, name: str, person_id: uuid.UUID) -> None:
    """The message may also offer to add or to pick the person just linked: that is done now."""
    for each in capture_store.parts_in(conn, user_id, key):
        if each.status != OFFERED:
            continue
        added = each.kind == "new_person" and lists.normalise(each.value["name"]) == lists.normalise(name)
        picked = each.kind == "person" and str(person_id) in each.value["people"]
        if added or picked:
            capture_store.set_status_in(conn, user_id, each.id, CONFIRMED)


def _confirm_above(
    conn: Connection,
    user_id: uuid.UUID,
    at: datetime,
    part: Stored,
    choice: str | uuid.UUID | None,
    above: str,
    seen: int | None,
    see_private: bool,
) -> uuid.UUID:
    """A payment above the balance, recorded as the user chose."""
    if part.kind != "payment" or above not in (ABOVE_REST, ABOVE_RAISE):
        raise ValueError("only a payment can be above a balance")
    item_id, currency = _offered_item(conn, user_id, part, choice, see_private)
    _lock_shown(conn, user_id, item_id, see_private)
    _require_direction(conn, user_id, item_id, part.value["direction"])
    _require(_row(conn, user_id, item_id, "item", "state") == ("open",))
    record = ledger.balance_in(conn, user_id, item_id)
    _require(record.currency == currency)
    if ledger.revision_in(conn, user_id, item_id) != seen:
        raise BalanceChanged(record.outstanding, currency)
    amount, key = Decimal(part.value["amount"]), entry_key(part.id)
    if above == ABOVE_RAISE:
        ledger.pay_above_in(conn, user_id, item_id, at, amount, key)
    else:
        _require(0 < record.outstanding < amount)
        ledger.record_in(conn, user_id, item_id, at, "repayment", record.outstanding, key)
    return item_id


def _confirm_person(
    conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored, choice: str | uuid.UUID | None, see_private: bool
) -> None:
    """The part names the people the message may mean, and `choice` is one of them."""
    if str(choice) not in part.value["people"]:
        raise ValueError("pick one of the people offered")
    _lock_shown(conn, user_id, part.item_id, see_private)
    if not see_private:
        lists.require_visible_entry_in(conn, user_id, "person", uuid.UUID(str(choice)))
    items.add_person_in(conn, user_id, part.item_id, at, uuid.UUID(str(choice)), part.value["role"])


def _confirm_new_person(
    conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored, choice: str | uuid.UUID | None, see_private: bool
) -> None:
    """Link the person of that name, adding one only when there is none. Several: `choice` says which."""
    name, role = part.value["name"], part.value["role"]
    also = part.value.get("words", ())
    person_id = lists.take_in(conn, user_id, "person", name, choice, see_private=see_private, words=also)
    _lock_shown(conn, user_id, part.item_id, see_private)
    if role:  # A name with no role words is only added.
        items.add_person_in(conn, user_id, part.item_id, at, person_id, role)


def _confirm_new_project(
    conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored, choice: str | uuid.UUID | None, see_private: bool
) -> None:
    """Link the project of that name, adding one only when there is none, to an item that still has no project."""
    project_id = lists.take_in(conn, user_id, "project", part.value["name"], see_private=see_private)
    _lock_shown(conn, user_id, part.item_id, see_private)
    query = "SELECT project_id FROM item WHERE user_id = %s AND id = %s"
    if conn.execute(query, [user_id, part.item_id]).fetchone()[0]:
        raise ValueError("the item already has a project")
    items.edit_in(conn, user_id, part.item_id, at, project_id=project_id)


def _confirm_pay_item(
    conn: Connection,
    user_id: uuid.UUID,
    at: datetime,
    part: Stored,
    choice: str | uuid.UUID | int | None,
    see_private: bool,
) -> uuid.UUID:
    """Make the item wait for the pay. `choice` is the day of the month it comes, or the item that is it."""
    lists.take_turns_adding(conn, user_id)
    follow_up_store.lock_waits(conn, user_id)  # Before any item lock, as `set_wait_in` asks.
    # An exact type: bool is a subclass of int.
    if type(choice) is int:
        pay_items = capture_store.known_in(conn, user_id, see_private=see_private).pay_items
        # One made since the offer, by another message's tap, is the one.
        awaited_id = pay_items[0] if len(pay_items) == 1 else _add_pay_item(conn, user_id, at, choice)
    else:
        awaited_id = uuid.UUID(str(choice))
    if not see_private:
        states.lock_items(conn, user_id, {part.item_id, awaited_id})
        for item_id in (part.item_id, awaited_id):
            states.require_visible_in(conn, user_id, item_id, see_private)
    follow_up.set_wait_in(conn, user_id, part.item_id, at, awaited_id)
    return awaited_id


def _add_pay_item(conn: Connection, user_id: uuid.UUID, at: datetime, day_of_month: int) -> uuid.UUID:
    """A monthly item on that day, from its next time."""
    if not 1 <= day_of_month <= 31:
        raise ValueError("a day of the month is 1 to 31")
    zone = load_calendar_in(conn, user_id, at, holidays.load()).zone
    day = at.astimezone(zone).date()
    # The next date that has the number: a repeat started on a shorter month's end would stay on that day.
    while day.day != day_of_month:
        day += timedelta(days=1)
    title = words.load()["wait"]["new_item"]
    item_id = items.create_in(conn, user_id, at, title, dates={"on": items.Day(day, day)}).item_id
    follow_up.set_repeat_in(conn, user_id, item_id, at, 1, "month")
    return item_id


def _clocks(conn: Connection, user_id: uuid.UUID, part: Stored) -> set[str]:
    """The part's two times as a tap names them: `HHMM` in the user's zone."""
    zone = zone_of(conn, user_id)
    return {f"{datetime.fromisoformat(part.value[key]).astimezone(zone):%H%M}" for key in ("at", "other")}


def _swap_time(
    conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored, wanted: str | None, see_private: bool
) -> bool | None:
    """Give the date whichever of the part's two times it does not have, when that one is `wanted` or none is.

    Whether the date changed, or None when it has neither time: it was changed since.
    """
    _lock_shown(conn, user_id, part.item_id, see_private)
    role = part.value["role"]
    first, other = (items.At(datetime.fromisoformat(part.value[key])) for key in ("at", "other"))
    current = _current_date(conn, user_id, part.item_id, role)
    if current not in (first, other):
        return None
    swapped = other if current == first else first
    if wanted and f"{swapped.instant.astimezone(zone_of(conn, user_id)):%H%M}" != wanted:
        return False
    # The date of a repeating item changes only with its repeat.
    with conn.transaction():
        columns = "repeat_every, repeat_unit, repeat_from, repeat_up_to"
        rule = _row(conn, user_id, part.item_id, "follow_up", columns)
        repeats = rule is not None and rule[0] is not None
        if repeats:
            follow_up.set_repeat_in(conn, user_id, part.item_id, at, None, None)
        items.set_date_in(conn, user_id, part.item_id, at, role, swapped)
        # A «2 o 3 días» repeat rebuilds `start` from `due`, so the `due` it made from `start` moves too.
        repeat_up_to = rule[3] if repeats else None
        if repeat_up_to is not None and role == "start":
            _move_due(conn, user_id, at, part.item_id, current, swapped)
        if repeats:
            follow_up.set_repeat_in(conn, user_id, part.item_id, at, *rule)
    return True


def _move_due(
    conn: Connection, user_id: uuid.UUID, at: datetime, item_id: uuid.UUID, start: items.At, swapped: items.At
) -> None:
    """Move the `due` at the time of `start` by as much as `start` moved."""
    due = _current_date(conn, user_id, item_id, "due")
    if isinstance(due, items.At) and (due.instant - start.instant) % timedelta(days=1) == timedelta():
        moved = items.At(due.instant + (swapped.instant - start.instant))
        items.set_date_in(conn, user_id, item_id, at, "due", moved)


def _confirm_day_off(
    conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored, choice: None, see_private: bool
) -> None:
    first, last = (date.fromisoformat(part.value[end]) for end in ("first", "last"))
    availability.add_day_in(conn, user_id, at, "off", first, last)


def _confirm_week(
    conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored, choice: None, see_private: bool
) -> None:
    value = part.value
    starts, ends = (time.fromisoformat(value[end]) for end in ("starts", "ends"))
    block = schedule.Block("work", tuple(value["weekdays"]), starts, ends)
    availability.set_blocks_in(conn, user_id, at, "work", [block])


def _confirm_timezone(
    conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored, choice: None, see_private: bool
) -> None:
    accounts.set_timezone_in(conn, user_id, part.value["zone"], at)


def _confirm_trip(
    conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored, choice: str | date | None, see_private: bool
) -> None:
    """`choice` is the day of the return."""
    if choice is None:
        raise ValueError("pick the day of the return")
    try:
        last = choice if isinstance(choice, date) else date.fromisoformat(str(choice))
    except ValueError:
        # The error of `fromisoformat` quotes what was sent.
        raise ValueError("the day of the return is not a date") from None
    availability.add_trip_in(conn, user_id, at, date.fromisoformat(part.value["day"]), last)


_CONFIRM = {
    "day_off": _confirm_day_off,
    "week": _confirm_week,
    "timezone": _confirm_timezone,
    "trip": _confirm_trip,
    "person": _confirm_person,
    "new_person": _confirm_new_person,
    "new_project": _confirm_new_project,
    "pay_item": _confirm_pay_item,
    "amount": _confirm_amount,
    "direction": _confirm_direction,
    "deposit": _confirm_deposit,
    "payment": _confirm_payment,
    "payment_new": _confirm_payment_new,
}
_NO_CHOICE = ("new_project", "deposit", "day_off", "week", "timezone")


def _retitle(
    conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored, parts: list[Stored], gone: set[uuid.UUID]
) -> None:
    """Rebuild the title from the message and the parts left, if nobody has changed it."""
    query = "SELECT title, source_text FROM item WHERE user_id = %s AND id = %s AND source_key = %s"
    row = conn.execute(query, [user_id, part.item_id, part.source_key]).fetchone()
    if not row:
        return  # The part is on an item another message made.
    title, message = row
    standing = [each for each in parts if each.status != REMOVED]
    left = parse.title(message, [each for each in standing if each.id not in gone]).strip()
    if title == parse.title(message, standing).strip() and left != title:
        items.edit_in(conn, user_id, part.item_id, at, title=left)


class _Changed(ValueError):
    """The value is no longer the one the part set."""


def _require(unchanged: bool) -> None:
    if not unchanged:
        raise _Changed


def _row(conn: Connection, user_id: uuid.UUID, item_id: uuid.UUID, table: str, columns: str) -> tuple | None:
    """The row one of the item's tables has for it. `table` and `columns` are written here, never received."""
    key = "id" if table == "item" else "item_id"
    query = f"SELECT {columns} FROM {table} WHERE user_id = %s AND {key} = %s"  # noqa: S608  table and columns written in this module
    return conn.execute(query, [user_id, item_id]).fetchone()


def _undo(conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored, parts: list[Stored]) -> list[Stored]:
    """Take back what an applied part set, and return every part that goes with it."""
    applied = {each.kind: each for each in parts if each.status == APPLIED}
    item_id, value = part.item_id, part.value
    gone = [part]
    if part.kind == "date":
        repeat = applied.get("repeat")
        if repeat and _is_repeated(conn, user_id, repeat, value["role"]):
            _undo_repeat(conn, user_id, at, repeat, parts)
            gone.append(repeat)
        _undo_date(conn, user_id, at, part)
    elif part.kind == "repeat":
        _undo_repeat(conn, user_id, at, part, parts)
    elif part.kind == "person":
        turn = applied.get("turn")
        if turn and value["role"] == "with" and _is_named(conn, user_id, value["people"][0], turn.value["name"]):
            _undo_turn(conn, user_id, at, turn)
            gone.append(turn)
        _undo_person(conn, user_id, at, part)
    elif part.kind == "turn":
        _undo_turn(conn, user_id, at, part)
    elif part.kind == "money":
        record = _row(conn, user_id, item_id, "money", "direction, currency")
        _require(record == (value["direction"], value["currency"]))
        ledger.remove_money_in(conn, user_id, item_id, at)
    elif part.kind == "pace":
        pace = _row(conn, user_id, item_id, "follow_up", "pace_every, pace_unit")
        _require(pace == (value["every"], value["unit"]))
        follow_up.set_pace_in(conn, user_id, item_id, at, None, None)
    elif part.kind == "on_ignore":
        _require(_row(conn, user_id, item_id, "follow_up", "on_ignore") == (value["on_ignore"],))
        follow_up.set_on_ignore_in(conn, user_id, item_id, at, None)
    elif part.kind == "wait":
        awaited = _row(conn, user_id, item_id, "follow_up", "waits_for_item_id")
        _require(awaited == (uuid.UUID(value["item_id"]),))
        follow_up.set_wait_in(conn, user_id, item_id, at, None)
    elif part.kind == "day_off":
        # With no id the day was already off: there is nothing of this message's to remove.
        _require("id" in value and availability.remove_day_in(conn, user_id, at, uuid.UUID(value["id"])))
    elif part.kind == "moment":
        _require(_row(conn, user_id, item_id, "item_availability", "moment") == (value["moment"],))
        availability.set_moment_in(conn, user_id, at, item_id, None)
    else:
        _undo_field(conn, user_id, at, part)
    return gone


# The kinds that are a column of the item: the column, its value in the part, and what it goes back to.
_ITEM_FIELDS = {
    "urgent": ("urgent", lambda _: True, False),
    "lock": ("is_private", lambda _: True, False),
    "category": ("category_id", lambda value: uuid.UUID(value["category"]), None),
    "project": ("project_id", lambda value: uuid.UUID(value["project"]), None),
}


def _undo_field(conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored) -> None:
    column, set_by, default = _ITEM_FIELDS[part.kind]
    _require(_row(conn, user_id, part.item_id, "item", column) == (set_by(part.value),))
    items.edit_in(conn, user_id, part.item_id, at, **{column: default})


def _current_date(conn: Connection, user_id: uuid.UUID, item_id: uuid.UUID, role: str) -> items.Day | items.At | None:
    found = _date_json(occurrences.dates_of(conn, user_id, item_id).get(role))
    return found and _date_value(found)


def _undo_date(conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored) -> None:
    value = part.value
    set_by_part = [_date_value(value)]
    if value["other"]:
        set_by_part.append(items.At(datetime.fromisoformat(value["other"])))
    _require(_current_date(conn, user_id, part.item_id, value["role"]) in set_by_part)
    items.set_date_in(conn, user_id, part.item_id, at, value["role"], None)


def _is_repeated(conn: Connection, user_id: uuid.UUID, repeat: Stored, role: str) -> bool:
    """Whether the repeat made this date its own: it moves with it, or the repeat moved it away."""
    occurrence = occurrences.occurrence_of(conn, user_id, repeat.item_id)
    return role in repeat.value["before"] or bool(occurrence and occurrence.role == role)


def _swaps(parts: list[Stored]) -> set[timedelta]:
    """How far a tap on one of the message's times may have moved a clock time, not moving it included."""
    moved = {timedelta()}
    for each in parts:
        if each.kind == "date" and each.value["other"]:
            gap = datetime.fromisoformat(each.value["other"]) - datetime.fromisoformat(each.value["at"])
            moved |= {gap, -gap}
    return moved


def _as_left(current: items.Day | items.At | None, made: dict | None, swaps: set[timedelta]) -> bool:
    """Whether the date is still the one the repeat left, a swapped time being the same date."""
    left = made and _date_value(made)
    if isinstance(current, items.At) and isinstance(left, items.At):
        return current.instant - left.instant in swaps
    return current == left


def _undo_repeat(conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored, parts: list[Stored]) -> None:
    """End the repeat. The dates it changed go back only if they are still the ones it left."""
    value, item_id = part.value, part.item_id
    rule = _row(conn, user_id, item_id, "follow_up", "repeat_every, repeat_unit, repeat_up_to, repeat_from")
    _require(rule == (value["every"], value["unit"], value["up_to"], value["repeat_from"]))
    swaps = _swaps(parts)
    untouched = all(
        _as_left(_current_date(conn, user_id, item_id, role), made, swaps) for role, made in value["made"].items()
    )
    follow_up.set_repeat_in(conn, user_id, item_id, at, None, None)
    if untouched:
        for role, before in value["before"].items():
            items.set_date_in(conn, user_id, item_id, at, role, before and _date_value(before))


def _undo_turn(conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored) -> None:
    turn = _row(conn, user_id, part.item_id, "follow_up", "turn_days, turn_anchor")
    _require(turn == (part.value["days"], date.fromisoformat(part.value["anchor"])))
    follow_up.set_turn_in(conn, user_id, part.item_id, at, None)


def _is_named(conn: Connection, user_id: uuid.UUID, person_id: str, said: str) -> bool:
    """Whether `said` is the first word of one of the person's names: the turn holds that word."""
    query = "SELECT name, also_called FROM person WHERE user_id = %s AND id = %s"
    row = conn.execute(query, [user_id, uuid.UUID(person_id)]).fetchone()
    names = [row[0], *row[1]] if row else []
    return any(words.fold(each).split()[0] == words.fold(said) for each in words.called(names))


def _undo_person(conn: Connection, user_id: uuid.UUID, at: datetime, part: Stored) -> None:
    person_id, role = uuid.UUID(part.value["people"][0]), part.value["role"]
    query = "SELECT 1 FROM item_person WHERE user_id = %s AND item_id = %s AND person_id = %s AND role = %s"
    _require(bool(conn.execute(query, [user_id, part.item_id, person_id, role]).fetchone()))
    # A record with entries says who they were with.
    _require(role != "counterparty" or not ledger.revision_in(conn, user_id, part.item_id))
    items.remove_person_in(conn, user_id, part.item_id, at, person_id, role)
    if part.value.get("made") or part.value.get("restored"):
        _archive_if_unused(conn, user_id, at, person_id, part)


def _archive_if_unused(conn: Connection, user_id: uuid.UUID, at: datetime, person_id: uuid.UUID, part: Stored) -> None:
    """A person this message added or restored goes back out of the list when no item has them."""
    # Locked first: a link being made to them waits, and one already made is then seen.
    conn.execute("SELECT 1 FROM person WHERE user_id = %s AND id = %s FOR UPDATE", [user_id, person_id])
    # One restored had items before: only those made since this message's keep them.
    query = (
        "SELECT 1 FROM item_person AS p JOIN item AS i ON i.user_id = p.user_id AND i.id = p.item_id"
        " WHERE p.user_id = %s AND p.person_id = %s AND (NOT %s OR i.created_at >="
        " (SELECT created_at FROM item WHERE user_id = %s AND id = %s))"
    )
    restored = bool(part.value.get("restored"))
    if not conn.execute(query, [user_id, person_id, restored, user_id, part.item_id]).fetchone():
        lists.archive_in(conn, user_id, "person", person_id, at)
