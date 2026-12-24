"""A message turned into an item and its parts (spec-capture.md).

`capture` opens the user's transaction and `capture_in` works inside one.
"""

import logging
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime

from psycopg import Connection

from brain import availability, capture_store, follow_up, follow_up_store, holidays, items, ledger, parse
from brain.calendar_store import load_calendar_in
from brain.capture_store import Stored
from brain.clock import require_aware
from brain.db.session import as_user, require_user
from brain.lists import MAX_NAME, check_text
from brain.parse import Known, Part, Reading
from brain.schedule import Calendar

log = logging.getLogger(__name__)

APPLIED, OFFERED = "applied", "offered"
# What is set after the item exists, in the order it is set: a turn needs the people, a repeat the dates, and the
# money record is refused or not according to the repeat.
_AFTER_CREATE_KINDS = ("repeat", "pace", "on_ignore", "turn", "moment", "money", "wait")
# What waits for a tap. An amount is never recorded without one.
_OFFERED_KINDS = ("person", "new_person", "trip", "amount", "direction")


@dataclass(frozen=True)
class Captured:
    item_id: uuid.UUID
    new: bool  # False on a repeat of the same source message
    parts: tuple[Stored, ...] = field(repr=False)
    understood: bool  # False when the rules raised or read nothing


@dataclass(frozen=True)
class Proposed:
    """Parts with no new item."""

    parts: tuple[Stored, ...] = field(repr=False)


def capture(
    conn: Connection,
    user_id: uuid.UUID,
    at: datetime,
    message: str,
    channel: str,
    message_id: int | str,
    position: int = 0,
) -> Captured | Proposed:
    """Make the item of a message. The same channel, message and position give the first result again."""
    with as_user(conn, user_id):
        return capture_in(conn, user_id, at, message, channel, message_id, position)


def capture_in(
    conn: Connection,
    user_id: uuid.UUID,
    at: datetime,
    message: str,
    channel: str,
    message_id: int | str,
    position: int = 0,
) -> Captured | Proposed:
    require_aware(at)
    require_user(conn, user_id)
    text = check_text(unicodedata.normalize("NFC", message))
    key = check_text(items.source_key(channel, message_id, position), MAX_NAME)
    # Two deliveries of one message take turns: the second finds what the first saved.
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"capture:{user_id}:{key}"])
    if earlier := _earlier(conn, user_id, key):
        return earlier

    calendar = load_calendar_in(conn, user_id, at, holidays.load())
    reading, known, failure = _read(conn, user_id, at, text, calendar)
    if deposit := _deposit(reading, known):
        held_item_id, part = deposit
        return Proposed(tuple(capture_store.add_in(conn, user_id, at, key, held_item_id, [(part, OFFERED)])))
    if any(part.kind == "wait" for part in reading.parts):
        follow_up_store.lock_waits(conn, user_id)  # Before any item lock, as `set_wait_in` asks.
    created, kept = _create(conn, user_id, at, key, reading, known, text)
    if not created.new:
        return _earlier(conn, user_id, key)
    if failure:
        log.warning("the rules failed on item %s: %s", created.item_id, failure)

    followed = _apply_rest(conn, user_id, at, created.item_id, kept)
    if len(followed) < len(kept):
        # The words of a refused part go back into the title.
        items.edit_in(conn, user_id, created.item_id, at, title=_title(text, followed))
    saved = capture_store.add_in(conn, user_id, at, key, created.item_id, followed)
    return Captured(created.item_id, True, tuple(saved), bool(saved))


def _earlier(conn: Connection, user_id: uuid.UUID, key: str) -> Captured | Proposed | None:
    """What this message already made, if anything."""
    parts = tuple(capture_store.parts_in(conn, user_id, key))
    query = "SELECT id FROM item WHERE user_id = %s AND source_key = %s"
    if row := conn.execute(query, [user_id, key]).fetchone():
        return Captured(row[0], False, parts, bool(parts))
    return Proposed(parts) if parts else None


def _read(
    conn: Connection, user_id: uuid.UUID, at: datetime, text: str, calendar: Calendar
) -> tuple[Reading, Known, str | None]:
    """The reading of the message and what was known, or empty ones and the type of what was raised."""
    try:
        # A savepoint, so a failed query leaves the transaction usable for the item.
        with conn.transaction():
            known = capture_store.known_in(conn, user_id)
            return parse.read(text, at, calendar.zone, known, calendar.is_asleep), known, None
    except Exception as error:  # Whatever a rule raises, the message must not be lost.
        return Reading((), text), Known(), type(error).__name__


def _deposit(reading: Reading, known: Known) -> tuple[uuid.UUID, Part] | None:
    """The open `held` item that money kept for its person goes to, and what is offered on it."""
    found = {part.kind: part for part in reading.parts}
    money, amount = found.get("money"), found.get("amount")
    if not (money and amount and money.value["direction"] == "held"):
        return None
    keepers = [
        part.value["people"]
        for part in reading.parts
        if part.kind == "person" and part.value["role"] == "counterparty"
    ]
    if len(keepers) != 1 or len(keepers[0]) != 1:
        return None
    for item_id, person_id, currency in known.held:
        if (str(person_id), currency) == (keepers[0][0], amount.value["currency"]):
            return item_id, Part("deposit", amount.value, amount.spans)
    return None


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
    conn: Connection, user_id: uuid.UUID, at: datetime, item_id: uuid.UUID, kept: list[tuple[Part, str]]
) -> list[tuple[Part, str]]:
    """Set what needs the item to exist, and drop the parts that were refused."""
    refused = []
    rest = [part for part, status in kept if status == APPLIED and part.kind in _AFTER_CREATE_KINDS]
    for part in sorted(rest, key=lambda each: _AFTER_CREATE_KINDS.index(each.kind)):
        try:
            # A savepoint of its own: a refused part is undone alone.
            with conn.transaction():
                _apply(conn, user_id, at, item_id, part)
        except ValueError:
            refused.append(part)
    # With no record there is nothing to offer the amount for.
    without_money = any(part.kind == "money" for part in refused)
    return [
        (part, status)
        for part, status in kept
        if part not in refused and not (without_money and part.kind == "amount")
    ]


def _apply(conn: Connection, user_id: uuid.UUID, at: datetime, item_id: uuid.UUID, part: Part) -> None:
    value = part.value
    if part.kind == "repeat":
        follow_up.set_repeat_in(
            conn, user_id, item_id, at, value["every"], value["unit"], value["repeat_from"], value["up_to"]
        )
    elif part.kind == "pace":
        follow_up.set_pace_in(conn, user_id, item_id, at, value["every"], value["unit"])
    elif part.kind == "on_ignore":
        follow_up.set_on_ignore_in(conn, user_id, item_id, at, value["on_ignore"])
    elif part.kind == "turn":
        anchor = date.fromisoformat(value["anchor"])
        follow_up.set_turn_in(conn, user_id, item_id, at, value["days"], anchor)
    elif part.kind == "money":
        ledger.set_money_in(conn, user_id, item_id, at, value["direction"], value["currency"])
    elif part.kind == "wait":
        follow_up.set_wait_in(conn, user_id, item_id, at, uuid.UUID(value["item_id"]))
    else:
        availability.set_moment_in(conn, user_id, at, item_id, value["moment"])
