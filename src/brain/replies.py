"""What a captured message gets back: the text and the buttons of its parts (spec-telegram.md section 4).

It reads only, inside the caller's `as_user`. A first reply and an edited one come from the same function.
"""

import uuid
from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import NamedTuple
from zoneinfo import ZoneInfo

from psycopg import Connection

# `messages` declares the setting `line_max_chars`.
from brain import callbacks, capture, capture_store, messages, occurrences, settings, words  # noqa: F401
from brain.callbacks import pack
from brain.calendar_store import zone_of
from brain.capture_store import Stored
from brain.db.session import require_user
from brain.errors import NotFound
from brain.layout import Button, Keyboard, day_text, fits, short
from brain.texts import texts

_ROLES = ("due", "start", "event", "reminder")
_DIRECTIONS = ("owe", "owed", "held", "advance")
_UNITS = ("day", "week", "month", "year")
_MOMENTS = ("free", "work", "office", "any")
_ON_IGNORE = ("escalate", "never")
# The kinds with a remove button of their own name; `date` and `person` may add which one.
_REMOVABLE = (
    "date", "person", "category", "project", "urgent", "lock", "repeat", "pace", "on_ignore", "turn", "moment",
    "money", "amount", "wait", "day_off",
)  # fmt: skip
_CONFIRMS_PER_ROW, _REMOVES_PER_ROW = 2, 3

# Every key a reply says, with its placeholders.
_KEYS = {
    "saved": ("title",), "removed": (), "unconfirmed": ("line",), "date": ("role", "day"), "range": ("first", "last"),
    "person": ("name",), "who": (), "new_person": ("name",), "category": ("name",), "project": ("name",),
    "urgent": (), "lock": (), "repeat": ("words",), "pace": ("words",), "turn": (), "moment": ("words",),
    "money": ("direction",), "amount": ("sum", "direction"), "amount_plain": ("sum",), "sum": ("amount", "currency"),
    "direction_unknown": (), "wait": ("title",), "pay_unknown": (), "trip": ("day",),
    "payment": ("sum",), "deposit": ("sum", "title"), "day_off": ("day",), "week": ("starts", "ends"),
    "timezone": ("zone",), "missing_amount": ("title",), "no_one": (), "nothing": (),
    "hourly_one": (), "hourly_many": ("n",),
    "confirm_amount": (), "change_currency": (), "confirm": (), "add_person": ("name",), "was": ("time",),
    "remove_date_role": ("role",), "remove_named": ("name",),
}  # fmt: skip
for _name, _placeholders in _KEYS.items():
    texts.declare(f"reply.{_name}", *_placeholders)
for _role in _ROLES:
    texts.declare(f"reply.role_{_role}")
for _direction in _DIRECTIONS:
    texts.declare(f"reply.direction_{_direction}")
    texts.declare(f"reply.choose_{_direction}")
for _unit in _UNITS:
    texts.declare(f"reply.every_one_{_unit}")
    texts.declare(f"reply.every_many_{_unit}", "n")
    texts.declare(f"reply.every_range_{_unit}", "n", "up_to")
for _moment in _MOMENTS:
    texts.declare(f"reply.moment_{_moment}")
for _choice in _ON_IGNORE:
    texts.declare(f"reply.on_ignore_{_choice}")
for _kind in _REMOVABLE:
    texts.declare(f"reply.remove_{_kind}")


class _Context(NamedTuple):
    conn: Connection
    user_id: uuid.UUID
    zone: ZoneInfo
    # Of the message, not of now: an edit days later writes the same days.
    year: int
    parts: Sequence[Stored]


def reply(
    conn: Connection, user_id: uuid.UUID, result: capture.Captured | capture.Proposed | capture.Answer
) -> tuple[str, Keyboard]:
    require_user(conn, user_id)
    if isinstance(result, capture.Answer):
        return _answer(conn, user_id, result), []
    head = []
    if isinstance(result, capture.Captured):
        head = [say("saved", title=_title(conn, user_id, result.item_id))]
    lines, confirms, removes = [], [], []
    if result.parts:
        ctx = _context(conn, user_id, result.parts)
        standing = [part for part in result.parts if part.status != capture.REMOVED]
        standing = _without_folded(standing)
        of_kind = Counter(part.kind for part in standing)
        for part in standing:
            lines.append(_line(ctx, part))
            if buttons := _confirm_buttons(ctx, part):
                confirms += _rows(buttons, _CONFIRMS_PER_ROW)
            if removal := _remove_button(ctx, part, of_kind[part.kind] > 1):
                removes.append(removal)
    text = _fitted(head + lines) or say("removed")
    return text, confirms + _rows(removes, _REMOVES_PER_ROW)


def of_source(conn: Connection, user_id: uuid.UUID, source_key: str) -> tuple[str, Keyboard]:
    """The reply of a stored message as things stand, for an edit after a tap."""
    require_user(conn, user_id)
    parts = tuple(capture_store.parts_in(conn, user_id, source_key))
    query = "SELECT id FROM item WHERE user_id = %s AND source_key = %s"
    if row := conn.execute(query, [user_id, source_key]).fetchone():
        return reply(conn, user_id, capture.Captured(row[0], False, parts, bool(parts)))
    if not parts:
        raise NotFound("no such message")
    return reply(conn, user_id, capture.Proposed(parts))


def say(name: str, /, **values: object) -> str:
    return texts.render(f"reply.{name}", **values)


def money_text(amount: Decimal, currency: str) -> str:
    """As «120 soles» or «12.50 dólares», with the names of the words file."""
    number = str(int(amount)) if amount == int(amount) else f"{amount:.2f}"
    names = words.load()["currencies"].get(currency, [currency])
    return say("sum", amount=number, currency=names[0] if amount == 1 else names[-1])


def _context(conn: Connection, user_id: uuid.UUID, parts: Sequence[Stored]) -> _Context:
    zone = zone_of(conn, user_id)
    query = "SELECT created_at FROM capture_part WHERE user_id = %s AND id = %s"
    created = conn.execute(query, [user_id, parts[0].id]).fetchone()[0]
    return _Context(conn, user_id, zone, created.astimezone(zone).year, parts)


def _without_folded(standing: list[Stored]) -> list[Stored]:
    """An amount's line says the direction, so the record and the question about it show only without one."""
    if any(part.kind == "amount" for part in standing):
        return [part for part in standing if part.kind not in ("money", "direction")]
    return standing


def _fitted(lines: list[str]) -> str:
    text = ""
    for line in lines:
        longer = f"{text}\n{line}" if text else line
        if not fits(longer):
            break
        text = longer
    return text


def _rows(buttons: list[Button], size: int) -> Keyboard:
    return [buttons[start : start + size] for start in range(0, len(buttons), size)]


def _button(label: str, code: str, *parts: uuid.UUID | str) -> Button:
    return {"text": label, "callback_data": pack(code, *parts)}


def _choose(label: str, part: Stored, choice: uuid.UUID | str = "") -> Button:
    return _button(label, callbacks.CHOOSE_PART, part.id, choice)


def _name(ctx: _Context, table: str, entry_id: uuid.UUID | str) -> str:
    """The name of a category, a project or a person, or the title of an item."""
    # `table` is written in this module, never received.
    column = "title" if table == "item" else "name"
    query = f"SELECT {column} FROM {table} WHERE user_id = %s AND id = %s"
    name = ctx.conn.execute(query, [ctx.user_id, entry_id]).fetchone()[0]
    return _cut(ctx.conn, ctx.user_id, name)


def _title(conn: Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> str:
    query = "SELECT title FROM item WHERE user_id = %s AND id = %s"
    return _cut(conn, user_id, conn.execute(query, [user_id, item_id]).fetchone()[0])


def _cut(conn: Connection, user_id: uuid.UUID, title: str) -> str:
    limit = settings.registry.value(conn, user_id, "line_max_chars")
    return title if len(title) <= limit else title[: limit - 1] + "…"


def _record(ctx: _Context, item_id: uuid.UUID) -> tuple[str, str] | None:
    """The direction and currency of the item's money, which a tap may have changed since the message."""
    query = "SELECT direction, currency FROM money WHERE user_id = %s AND item_id = %s"
    return ctx.conn.execute(query, [ctx.user_id, item_id]).fetchone()


def _day(ctx: _Context, value: str) -> str:
    return day_text(date.fromisoformat(value), ctx.year)


def _span(ctx: _Context, first: str, last: str) -> str:
    if first == last:
        return _day(ctx, first)
    return say("range", first=_day(ctx, first), last=_day(ctx, last))


def _current_instant(ctx: _Context, part: Stored) -> datetime | None:
    dated = occurrences.dates_of(ctx.conn, ctx.user_id, part.item_id).get(part.value["role"])
    return dated and dated.at


def _role(ctx: _Context, part: Stored) -> str:
    """The word before a date: what `on` and `start` mean depends on whether the other was said."""
    roles = {each.value["role"] for each in ctx.parts if each.kind == "date"}
    role = part.value["role"]
    if role == "start":
        return say("role_reminder" if "on" in roles else "role_start")
    return say("role_due" if role == "due" else "role_event")


def _date_line(ctx: _Context, part: Stored) -> str:
    value = part.value
    if not value["at"]:
        return say("date", role=_role(ctx, part), day=_span(ctx, value["first"], value["last"]))
    at = datetime.fromisoformat(value["at"])
    # A tap may have swapped it for its other time.
    if value["other"] and part.status == capture.APPLIED:
        current = _current_instant(ctx, part)
        if current == datetime.fromisoformat(value["other"]):
            at = current
    local = at.astimezone(ctx.zone)
    return say("date", role=_role(ctx, part), day=f"{day_text(local.date(), ctx.year)} {local:%H:%M}")


def _every(value: dict) -> str:
    every, unit, up_to = value["every"], value["unit"], value.get("up_to")
    if unit == "hour":
        return say("hourly_one") if every == 1 else say("hourly_many", n=every)
    if up_to:
        return say(f"every_range_{unit}", n=every, up_to=up_to)
    return say(f"every_one_{unit}") if every == 1 else say(f"every_many_{unit}", n=every)


def _amount_line(ctx: _Context, part: Stored) -> str:
    amount = Decimal(part.value["amount"])
    record = _record(ctx, part.item_id)
    if not record:
        return say("amount_plain", sum=money_text(amount, part.value["currency"]))
    direction, currency = record
    return say("amount", sum=money_text(amount, currency), direction=say(f"direction_{direction}"))


def _payment_line(ctx: _Context, part: Stored) -> str:
    amount = Decimal(part.value["amount"])
    currencies = {each["currency"] for each in part.value["items"]}
    total = money_text(amount, currencies.pop()) if len(currencies) == 1 else f"{amount:f}"
    return say("payment", sum=total)


def _person_line(ctx: _Context, part: Stored) -> str:
    people = part.value["people"]
    if len(people) > 1:
        query = "SELECT person_id FROM item_person WHERE user_id = %s AND item_id = %s AND role = %s"
        rows = ctx.conn.execute(query, [ctx.user_id, part.item_id, part.value["role"]])
        linked = [str(person_id) for (person_id,) in rows if str(person_id) in people]
        if part.status == capture.OFFERED or not linked:
            return say("who")
        people = linked
    return say("person", name=_name(ctx, "person", people[0]))


def _wait_line(ctx: _Context, part: Stored) -> str:
    query = "SELECT waits_for_item_id FROM follow_up WHERE user_id = %s AND item_id = %s"
    row = ctx.conn.execute(query, [ctx.user_id, part.item_id]).fetchone()
    awaited = part.value.get("item_id") or (row and row[0])
    return say("wait", title=_name(ctx, "item", awaited)) if awaited else say("pay_unknown")


def _line(ctx: _Context, part: Stored) -> str:
    value = part.value
    match part.kind:
        case "date":
            line = _date_line(ctx, part)
        case "person":
            line = _person_line(ctx, part)
        case "new_person":
            key = "new_person" if part.status == capture.OFFERED else "person"
            line = say(key, name=value["name"])
        case "category" | "project":
            line = say(part.kind, name=_name(ctx, part.kind, value[part.kind]))
        case "urgent" | "lock" | "turn":
            line = say(part.kind)
        case "repeat" | "pace":
            line = say(part.kind, words=_every(value))
        case "on_ignore":
            line = say(f"on_ignore_{value['on_ignore']}")
        case "moment":
            line = say("moment", words=say(f"moment_{value['moment']}"))
        case "money":
            line = say("money", direction=say(f"direction_{value['direction']}"))
        case "direction":
            record = _record(ctx, part.item_id)
            if record:
                line = say("money", direction=say(f"direction_{record[0]}"))
            else:
                line = say("direction_unknown")
        case "amount":
            line = _amount_line(ctx, part)
        case "wait" | "pay_item":
            line = _wait_line(ctx, part)
        case "trip":
            line = say("trip", day=_day(ctx, value["day"]))
        case "payment":
            line = _payment_line(ctx, part)
        case "deposit":
            total = money_text(Decimal(value["amount"]), value["currency"])
            line = say("deposit", sum=total, title=_name(ctx, "item", part.item_id))
        case "day_off":
            line = say("day_off", day=_span(ctx, value["first"], value["last"]))
        case "week":
            line = say("week", starts=value["starts"], ends=value["ends"])
        case "timezone":
            line = say("timezone", zone=value["zone"])
        case _:
            raise ValueError("a part of an unknown kind")
    money_offered = part.kind in ("amount", "payment", "deposit") and part.status == capture.OFFERED
    return say("unconfirmed", line=line) if money_offered else line


def _confirm_buttons(ctx: _Context, part: Stored) -> list[Button]:
    if part.kind == "date" and part.status == capture.APPLIED and part.value["other"]:
        return _swap_button(ctx, part)
    # The direction of an amount is asked with the amount's line, whose own part hides it.
    if part.kind == "amount" and part.status == capture.OFFERED:
        return _amount_buttons(ctx, part)
    if part.status != capture.OFFERED:
        return []
    match part.kind:
        case "direction":
            return _direction_buttons(part)
        case "person":
            return [_choose(short(_name(ctx, "person", each)), part, uuid.UUID(each)) for each in part.value["people"]]
        case "new_person":
            return [_choose(say("add_person", name=short(part.value["name"])), part)]
        case "pay_item":
            pay_items = capture_store.known_in(ctx.conn, ctx.user_id).pay_items
            return [_choose(short(_name(ctx, "item", each)), part, each) for each in pay_items]
        case "payment":
            offered = [uuid.UUID(each["item_id"]) for each in part.value["items"]]
            return [_choose(short(_name(ctx, "item", each)), part, each) for each in offered]
        case "deposit" | "week" | "day_off" | "timezone":
            return [_choose(say("confirm"), part)]
        case _:  # A trip waits for the day of the return, which is asked in words.
            return []


def _direction_buttons(part: Stored) -> list[Button]:
    return [_choose(say(f"choose_{each}"), part, each) for each in _DIRECTIONS]


def _amount_buttons(ctx: _Context, part: Stored) -> list[Button]:
    """With no record the amount cannot be written: first the direction is asked."""
    record = _record(ctx, part.item_id)
    if not record:
        asked = [each for each in ctx.parts if each.kind == "direction" and each.status == capture.OFFERED]
        return [button for each in asked for button in _direction_buttons(each)]
    buttons = [_choose(say("confirm_amount"), part)]
    # shortcut: with more than two currencies only the first other one is offered.
    others = [code for code in words.load()["currencies"] if code != record[1]]
    if others:
        buttons.append(_choose(say("change_currency"), part, others[0]))
    return buttons


def _swap_button(ctx: _Context, part: Stored) -> list[Button]:
    """The time the date does not have now; none when it was changed since."""
    first, other = (datetime.fromisoformat(part.value[key]) for key in ("at", "other"))
    current = _current_instant(ctx, part)
    if current not in (first, other):
        return []
    local = (other if current == first else first).astimezone(ctx.zone)
    return [_choose(say("was", time=f"{local:%H:%M}"), part, f"{local:%H%M}")]


def _remove_button(ctx: _Context, part: Stored, several: bool) -> Button | None:
    # An offered amount can be taken out too, as the example of the spec shows.
    removable = part.status == capture.APPLIED or (part.kind == "amount" and part.status == capture.OFFERED)
    if not removable:
        return None
    if part.kind == "day_off" and "id" not in part.value:
        return None  # The day was already off: there is nothing of this message's to remove.
    if part.kind not in _REMOVABLE:
        return None
    if several and part.kind == "date":
        label = say("remove_date_role", role=_role(ctx, part))
    elif several and part.kind == "person":
        label = say("remove_named", name=short(_name(ctx, "person", part.value["people"][0])))
    else:
        label = say(f"remove_{part.kind}")
    return _button(label, callbacks.REMOVE_PART, part.id)


def _answer(conn: Connection, user_id: uuid.UUID, answer: capture.Answer) -> str:
    if answer.kind == "no_one":
        return say("no_one")
    lines = []
    for row in answer.rows:
        if row.person_id:
            query = "SELECT name FROM person WHERE user_id = %s AND id = %s"
            lines.append(conn.execute(query, [user_id, row.person_id]).fetchone()[0])
        elif row.item_id:
            lines.append(say("missing_amount", title=_title(conn, user_id, row.item_id)))
        else:
            lines.append(money_text(row.amount, row.currency))
    return _fitted(lines) or say("nothing")
