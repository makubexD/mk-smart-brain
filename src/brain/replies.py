"""What a captured message gets back: the text and the buttons of its parts (spec-telegram.md section 4).

It reads only, inside the caller's `as_user`. A first reply and an edited one come from the same function.
"""

import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import NamedTuple
from zoneinfo import ZoneInfo

from psycopg import Connection

# `messages` declares the setting `line_max_chars`.
from brain import (
    callbacks,
    capture,
    capture_store,
    layout,
    ledger,
    messages,  # noqa: F401  declares line_max_chars
    occurrences,
    settings,
    words,
)  # fmt: skip
from brain.calendar_store import zone_of
from brain.callbacks import pack
from brain.capture_store import Stored
from brain.db.session import as_user, require_user
from brain.errors import AboveBalance, BalanceChanged, NotFound, SeveralPeople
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
    "money", "amount", "wait", "day_off", "payment_new",
)  # fmt: skip
# The name said of each kind that can be refused when set. An amount goes with its money.
_REFUSED_AS = {
    "repeat": "repeat", "pace": "pace", "on_ignore": "on_ignore", "turn": "turn", "moment": "moment",
    "money": "money", "amount": "money", "wait": "wait",
}  # fmt: skip
_CONFIRMS_PER_ROW, _REMOVES_PER_ROW = 2, 3
# The choice of «Cambiar moneda»: it asks which one, and no currency code looks like it.
_ASK_CURRENCY = "?"
# How many parts follow the code of each tap on a reply.
_PART_TAPS = {
    callbacks.REMOVE_PART: 1, callbacks.CHOOSE_PART: 2, callbacks.REDRAW_REPLY: 1, callbacks.PART_ABOVE: 4,
}  # fmt: skip
# The choice of a `pa` button, by its letter.
_ABOVE = {"r": capture.ABOVE_REST, "u": capture.ABOVE_RAISE}
# The kinds whose choice is the id of a person or an item.
_ID_CHOICES = ("person", "new_person", "payment", "payment_new", "pay_item")

# Every key a reply says, with its placeholders.
_KEYS = {
    "saved": ("title",), "removed": (), "unconfirmed": ("line",), "date": ("role", "day"), "range": ("first", "last"),
    "person": ("name",), "who": (), "new_person": ("name",), "category": ("name",), "project": ("name",),
    "new_project": ("name",), "add_project": ("name",),
    "urgent": (), "lock": (), "repeat": ("words",), "pace": ("words",), "turn": (), "moment": ("words",),
    "money": ("direction",), "amount": ("sum", "direction"), "amount_plain": ("sum",), "sum": ("amount", "currency"),
    "direction_unknown": (), "wait": ("title",), "pay_unknown": (), "trip": ("day",),
    "payment": ("sum",), "deposit": ("sum", "title"), "day_off": ("day",), "week": ("starts", "ends"),
    "timezone": ("zone",), "missing_amount": ("title",), "no_one": (), "nothing": (),
    "hourly_one": (), "hourly_many": ("n",),
    "confirm_amount": (), "change_currency": (), "confirm": (), "add_person": ("name",), "was": ("time",),
    "remove_date_role": ("role",), "remove_named": ("name",), "undo_person": ("name",),
    "not_applied": ("parts",), "past": ("line",),
}  # fmt: skip
for _name, _placeholders in _KEYS.items():
    texts.declare(f"reply.{_name}", *_placeholders)
# What is said of a payment above the balance, under a reply and on a view.
for _name in ("changed", "skip", "unknown"):
    texts.declare(f"money.{_name}")
texts.declare("money.paid_new")
texts.declare("money.no_debt", "name")
texts.declare("money.above", "left")
texts.declare("money.rest", "left")
texts.declare("money.raise", "amount")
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
for _refused in set(_REFUSED_AS.values()):
    texts.declare(f"reply.refused_{_refused}")


@dataclass(frozen=True)
class Tapped:
    """What a tap answers, what the message becomes, and what is said besides. Its texts are kept out of `repr`."""

    toast: str | None = field(default=None, repr=False)
    edit: tuple[str, Keyboard] | None = field(default=None, repr=False)
    notice: tuple[str, Keyboard] | None = field(default=None, repr=False)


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
    # Only the first reply knows what was refused: a redraw after a tap says nothing of it.
    if isinstance(result, capture.Captured) and result.not_recorded:
        names = dict.fromkeys(say(f"refused_{_REFUSED_AS[kind]}") for kind in result.not_recorded)
        lines.append(say("not_applied", parts=", ".join(names)))
    text = _fitted(head + lines) or say("removed")
    last_rows = _rows(removes, _REMOVES_PER_ROW)
    if isinstance(result, capture.Captured):
        edit = _button(layout.say("edit"), callbacks.ASK_TITLE, result.item_id)
        last_rows[-1:] = [[*(last_rows[-1] if last_rows else []), edit]]
    return text, confirms + last_rows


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


def tap(conn: Connection, user_id: uuid.UUID, at: datetime, code: str, parts: Sequence[str]) -> Tapped:
    """Do what a button of a reply asks. It opens its own transactions, so what it wrote stays written."""
    gone = layout.say("gone")
    try:
        if len(parts) != _PART_TAPS[code]:
            return Tapped(gone)
        with as_user(conn, user_id):
            part = capture_store.part_in(conn, user_id, callbacks.to_id(parts[0]))
    except KeyError, ValueError, NotFound:
        return Tapped(gone)
    toast, keyboard, notice, offer, item_id = None, None, None, None, None
    try:
        if code == callbacks.REMOVE_PART:
            after = capture.remove_part(conn, user_id, part.id, at)
            # A part that could not be undone stays as it was.
            if after.status in (capture.APPLIED, capture.OFFERED):
                toast = gone
        elif code == callbacks.REDRAW_REPLY:
            pass  # «Volver»: it writes nothing, and the reply is redrawn below.
        elif code == callbacks.PART_ABOVE:
            item_id, choice, seen = callbacks.to_id(parts[1]), _ABOVE[parts[2]], callbacks.to_int(parts[3])
            after = capture.confirm_part(conn, user_id, part.id, at, item_id, above=choice, seen=seen)
            if after.status == capture.CONFIRMED:
                notice = _settled(conn, user_id, part)
        elif part.kind == "amount" and parts[1] == _ASK_CURRENCY:
            if part.status == capture.OFFERED:
                back = _button(layout.say("back"), callbacks.REDRAW_REPLY, part.id)
                keyboard = [_currency_buttons(part), [back]]
        else:
            picked = _choice(part.kind, parts[1])
            # Of a payment, the item tapped: what an offer above its balance is about.
            item_id = picked if part.kind == "payment" else None
            after = capture.confirm_part(conn, user_id, part.id, at, picked)
            # Also on a repeated tap: a send that failed after the confirm would otherwise lose the notice.
            if after.status == capture.CONFIRMED:
                notice = _settled(conn, user_id, part)
    except SeveralPeople as error:
        with as_user(conn, user_id):
            keyboard = [[_choose(short(_person_name(conn, user_id, each)), part, each)] for each in error.people]
    except AboveBalance:
        # Only a payment takes from a balance, so the item tapped is known.
        toast, offer = _offer_above(conn, user_id, part, item_id)
    except BalanceChanged:
        toast, offer = _offer_above(conn, user_id, part, item_id)
        toast = toast or texts.render("money.changed")
    except KeyError, ValueError, NotFound:
        toast = gone
    with as_user(conn, user_id):
        text, redrawn = of_source(conn, user_id, part.source_key)
    if offer:
        asked, keyboard = offer
        text = f"{text}\n{asked}"
    return Tapped(toast, (text, keyboard or redrawn), notice)


def _offer_above(
    conn: Connection, user_id: uuid.UUID, part: Stored, item_id: uuid.UUID
) -> tuple[str | None, tuple[str, Keyboard] | None]:
    """What to say in a toast and what to offer for a payment above the balance of `item_id`. Neither when the
    payment fits now: the reply has its «Confirmar».
    """
    amount = Decimal(part.value["amount"])
    with as_user(conn, user_id):
        query = "SELECT state FROM item WHERE user_id = %s AND id = %s"
        if conn.execute(query, [user_id, item_id]).fetchone() != ("open",):
            return layout.say("gone"), None
        # With the amount of the debt missing there is nothing to offer.
        if "repayment" not in ledger.entry_types_in(conn, user_id, item_id):
            return texts.render("money.unknown"), None
        record = ledger.balance_in(conn, user_id, item_id)
        revision = ledger.revision_in(conn, user_id, item_id)
    if amount <= record.outstanding:
        return None, None

    def choose(letter: str) -> str:
        return pack(callbacks.PART_ABOVE, part.id, item_id, letter, str(revision))

    skip = pack(callbacks.REDRAW_REPLY, part.id)
    return None, money_above(amount, record.outstanding, record.currency, choose("r"), choose("u"), skip)


def money_above(
    amount: Decimal, left: Decimal, currency: str, rest: str, raised: str | None, skip: str
) -> tuple[str, Keyboard]:
    """The question and the buttons for an `amount` above what is `left`. `rest`, `raised` and `skip` are the data of
    the buttons; `raised` is None where the debt cannot be raised. With nothing left there is no «only the rest».
    """
    left_words = money_text(left, currency)
    buttons = []
    if left > 0:
        buttons.append((texts.render("money.rest", left=left_words), rest))
    if raised:
        buttons.append((texts.render("money.raise", amount=money_text(amount, currency)), raised))
    buttons.append((texts.render("money.skip"), skip))
    rows = [[{"text": label, "callback_data": data}] for label, data in buttons]
    return texts.render("money.above", left=left_words), rows


def say(name: str, /, **values: object) -> str:
    return texts.render(f"reply.{name}", **values)


def money_text(amount: Decimal, currency: str) -> str:
    """As «120 soles» or «12.50 dólares», with the names of the words file."""
    number, name = money_words(amount, currency)
    return say("sum", amount=number, currency=name)


def money_words(amount: Decimal, currency: str) -> tuple[str, str]:
    number = str(int(amount)) if amount == int(amount) else f"{amount:.2f}"
    names = words.load()["currencies"].get(currency, [currency])
    return number, names[0] if amount == 1 else names[-1]


def _choice(kind: str, said: str) -> str | uuid.UUID | None:
    """What a `pc` button picked, read by the kind of its part."""
    if kind in _ID_CHOICES:
        return callbacks.to_id(said) if said else None
    return said or None


def _settled(conn: Connection, user_id: uuid.UUID, part: Stored) -> tuple[str, Keyboard] | None:
    """The notice of a payment that closed its item. A bill stays open, so it has none."""
    query = (
        "SELECT c.id, c.item_id FROM completion AS c"
        " JOIN item AS i ON i.user_id = c.user_id AND i.id = c.item_id AND i.state = 'done'"
        " WHERE c.user_id = %s AND c.request_key = %s AND c.undone_at IS NULL"
    )
    with as_user(conn, user_id):
        row = conn.execute(query, [user_id, f"ledger:{capture.entry_key(part.id)}"]).fetchone()
        if not row:
            return None
        completion_id, item_id = row
        said = layout.say("settled", title=_title(conn, user_id, item_id))
    return said, [[_button(layout.say("undo"), callbacks.UNDO_DONE, item_id, completion_id)]]


def _currency_buttons(part: Stored) -> list[Button]:
    return [_choose(names[-1].capitalize(), part, code) for code, names in words.load()["currencies"].items()]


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
    query = f"SELECT {column} FROM {table} WHERE user_id = %s AND id = %s"  # noqa: S608  table and column written in this module
    name = ctx.conn.execute(query, [ctx.user_id, entry_id]).fetchone()[0]
    return _cut(ctx.conn, ctx.user_id, name)


def _person_name(conn: Connection, user_id: uuid.UUID, person_id: uuid.UUID) -> str:
    query = "SELECT name FROM person WHERE user_id = %s AND id = %s"
    return conn.execute(query, [user_id, person_id]).fetchone()[0]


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


def every_words(value: dict) -> str:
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
            if value.get("past"):
                line = say("past", line=line)
        case "person":
            line = _person_line(ctx, part)
        case "new_person":
            key = "new_person" if part.status == capture.OFFERED else "person"
            line = say(key, name=value["name"])
        case "new_project":
            key = "new_project" if part.status == capture.OFFERED else "project"
            line = say(key, name=value["name"])
        case "category" | "project":
            line = say(part.kind, name=_name(ctx, part.kind, value[part.kind]))
        case "urgent" | "lock" | "turn":
            line = say(part.kind)
        case "repeat" | "pace":
            line = say(part.kind, words=every_words(value))
        case "on_ignore":
            line = say(f"on_ignore_{value['on_ignore']}")
        case "moment":
            line = say("moment", words=say(f"moment_{value['moment']}"))
        case "money":
            line = say("money", direction=say(f"direction_{value['direction']}"))
        case "direction":
            record = _record(ctx, part.item_id)
            line = say("money", direction=say(f"direction_{record[0]}")) if record else say("direction_unknown")
        case "amount":
            line = _amount_line(ctx, part)
        case "wait" | "pay_item":
            line = _wait_line(ctx, part)
        case "trip":
            line = say("trip", day=_day(ctx, value["day"]))
        case "payment":
            line = _payment_line(ctx, part)
        case "payment_new":
            # Once recorded there is a debt, so only the payment is said.
            if part.status == capture.CONFIRMED:
                line = say("payment", sum=money_text(Decimal(value["amount"]), value["currency"]))
            else:
                line = texts.render("money.no_debt", name=value["name"])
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
        case "new_project":
            return [_choose(say("add_project", name=short(part.value["name"])), part)]
        case "pay_item":
            pay_items = capture_store.known_in(ctx.conn, ctx.user_id).pay_items
            buttons = [_choose(short(_name(ctx, "item", each)), part, each) for each in pay_items]
            return [*buttons, _button(layout.say("pay_day"), callbacks.ASK_PART, part.id)]
        case "payment":
            offered = [uuid.UUID(each["item_id"]) for each in part.value["items"]]
            return [_choose(short(_name(ctx, "item", each)), part, each) for each in offered]
        case "payment_new":
            return [_choose(texts.render("money.paid_new"), part)]
        case "deposit" | "week" | "day_off" | "timezone":
            return [_choose(say("confirm"), part)]
        case "trip":  # The day of the return is asked in words.
            return [_button(layout.say("trip_return"), callbacks.ASK_PART, part.id)]
        case _:
            return []


def _direction_buttons(part: Stored) -> list[Button]:
    return [_choose(say(f"choose_{each}"), part, each) for each in _DIRECTIONS]


def _amount_buttons(ctx: _Context, part: Stored) -> list[Button]:
    """With no record the amount cannot be written: first the direction is asked."""
    record = _record(ctx, part.item_id)
    if not record:
        asked = [each for each in ctx.parts if each.kind == "direction" and each.status == capture.OFFERED]
        return [button for each in asked for button in _direction_buttons(each)]
    return [_choose(say("confirm_amount"), part), _choose(say("change_currency"), part, _ASK_CURRENCY)]


def _swap_button(ctx: _Context, part: Stored) -> list[Button]:
    """The time the date does not have now; none when it was changed since."""
    first, other = (datetime.fromisoformat(part.value[key]) for key in ("at", "other"))
    current = _current_instant(ctx, part)
    if current not in (first, other):
        return []
    local = (other if current == first else first).astimezone(ctx.zone)
    return [_choose(say("was", time=f"{local:%H:%M}"), part, f"{local:%H%M}")]


def _remove_button(ctx: _Context, part: Stored, several: bool) -> Button | None:
    # An offered amount can be taken out too, as the example of the spec shows, and so can an offered payment.
    offered_money = part.kind in ("amount", "payment_new") and part.status == capture.OFFERED
    removable = part.status == capture.APPLIED or offered_money
    if not removable:
        return None
    if part.kind == "day_off" and "id" not in part.value:
        return None  # The day was already off: there is nothing of this message's to remove.
    if part.kind not in _REMOVABLE:
        return None
    if several and part.kind == "date":
        label = say("remove_date_role", role=_role(ctx, part))
    elif part.kind == "person" and (several or "made" in part.value):
        # "made" is on a person saved without a tap: the button takes the saving back.
        key = "undo_person" if "made" in part.value else "remove_named"
        label = say(key, name=short(_name(ctx, "person", part.value["people"][0])))
    else:
        label = say(f"remove_{part.kind}")
    return _button(label, callbacks.REMOVE_PART, part.id)


def _answer(conn: Connection, user_id: uuid.UUID, answer: capture.Answer) -> str:
    if answer.kind == "no_one":
        return say("no_one")
    lines = []
    for row in answer.rows:
        if row.person_id:
            lines.append(_person_name(conn, user_id, row.person_id))
        elif row.item_id:
            lines.append(say("missing_amount", title=_title(conn, user_id, row.item_id)))
        else:
            lines.append(money_text(row.amount, row.currency))
    return _fitted(lines) or say("nothing")
