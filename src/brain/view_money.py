"""What a money tap on a view does. It calls `ledger` and holds no rule of its own."""

import uuid
import zlib
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal

import psycopg

from brain import (
    calendar_store,
    callbacks,
    follow_up_store,
    item_taps,
    items,
    layout,
    ledger,
    lists,
    prompts,
    screen_text,
    settings,
    view_money_text,
    views,
    words,
)  # fmt: skip
from brain.errors import AboveBalance, HeldOpen, NotFound

# The directions a repeating item takes: each of its dates is money that goes one way or the other.
_REPEATING = ("owe", "owed")
# `bot_prompt.seen` is a signed 32-bit integer.
_MAX_SEEN = 2**31 - 1


def _direction(text: str) -> str:
    return {way: way for way in ledger.DIRECTIONS}[text]


def _entry_type(text: str) -> str:
    # Which of these the item takes is the ledger's to say, when the button is tapped.
    types = ("principal", "repayment", "adjustment_up", "adjustment_down", "write_off")
    return {entry_type: entry_type for entry_type in types}[text]


def _currency(text: str) -> str:
    return {code: code for code in words.load()["currencies"]}[text]


def _above_type(letter: str) -> str:
    return view_money_text.ABOVE_TYPES[letter]


def _field(text: str) -> str:
    return {field: field for field in callbacks.FIELDS}[text]


# What each value of a money action is read with.
VALUES: dict[str, tuple[Callable[[str], object], ...]] = {
    callbacks.MONEY_MENU: (),
    callbacks.NEW_MONEY: (_direction,),
    callbacks.CURRENCY_MENU: (),
    callbacks.SET_CURRENCY: (_currency,),
    callbacks.DIRECTION_MENU: (),
    callbacks.SET_DIRECTION: (_direction,),
    callbacks.REMOVE_MONEY: (),
    callbacks.ASK_ENTRY: (_entry_type,),
    callbacks.FIELD_MENU: (_field,),
    callbacks.ASK_FIELD: (_field,),
    callbacks.REMOVE_FIELD: (_field,),
    callbacks.HISTORY: (callbacks.to_int,),
    callbacks.REVERSE: (callbacks.to_id, callbacks.to_int),
    callbacks.PAY_REST: (_above_type, callbacks.to_cents, callbacks.to_int),
    callbacks.PAY_RAISE: (_above_type, callbacks.to_cents, callbacks.to_int),
}
# The buttons of an offer. They look for what they wrote before they ask for an open item: a raise closes it.
PAYS = frozenset({callbacks.PAY_REST, callbacks.PAY_RAISE})
# What a closed item takes too: whether it does is for each to say.
ON_CLOSED = PAYS | {callbacks.REVERSE}
# The actions that only change the buttons under the view.
MENUS = frozenset({callbacks.MONEY_MENU, callbacks.CURRENCY_MENU, callbacks.DIRECTION_MENU, callbacks.FIELD_MENU})


def offered_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    """Whether the view has «Dinero»: an item that repeats from when it is done can have no record."""
    if ledger.has_money_in(conn, user_id, item_id):
        return True
    repeat = follow_up_store.repeat_of(conn, user_id, item_id)
    return repeat is None or repeat.repeat_from != "done"


def fields_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> dict[str, bool]:
    """The amounts the item's record takes beside its entries, and whether each is set."""
    if not ledger.has_money_in(conn, user_id, item_id):
        return {}
    record = ledger.balance_in(conn, user_id, item_id)
    total, usual = callbacks.FIELDS
    fields = {}
    if record.direction == "advance":
        fields[total] = record.agreed_total is not None
    if follow_up_store.repeat_of(conn, user_id, item_id):
        fields[usual] = record.usual_amount is not None
    return fields


def set_field_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    field: str,
    amount: Decimal | None,
    currency: str | None = None,
) -> None:
    """None removes it. ValueError for an amount in a currency that is not the record's."""
    record = ledger.balance_in(conn, user_id, item_id)
    if currency not in (None, record.currency):
        raise ValueError("an amount in another currency")
    if field == callbacks.FIELDS[0]:
        # With no currency the record keeps its own.
        ledger.set_money_in(conn, user_id, item_id, at, record.direction, agreed_total=amount)
    else:
        ledger.set_usual_amount_in(conn, user_id, item_id, at, amount)


def held_item_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, person_id: uuid.UUID, request_key: str
) -> uuid.UUID | None:
    """The item that keeps the person's money in the default currency: the open one, or a new one.

    The same `request_key` gives the same item. None when the item it made no longer keeps their money.
    """
    [name] = [entry.name for entry in lists.entries_in(conn, user_id, "person", archived=True) if entry.id == person_id]
    try:
        # The ledger's pair check says who already holds it: the item made for that is rolled back.
        with conn.transaction():
            title = view_money_text.say("held_title", name=name)
            people = [(person_id, "counterparty")]
            created = items.create_in(conn, user_id, at, title, people=people, source_key=request_key)
            if created.new:
                ledger.set_money_in(conn, user_id, created.item_id, at, "held")
            elif not _keeps_in(conn, user_id, created.item_id, person_id):
                return None
    except HeldOpen as held:
        return held.item_id
    return created.item_id


def _keeps_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, person_id: uuid.UUID) -> bool:
    """Whether the item is open `held` money of the person."""
    view = views.get_in(conn, user_id, item_id)
    return (
        view.item.state == "open"
        and ledger.has_money_in(conn, user_id, item_id)
        and ledger.balance_in(conn, user_id, item_id).direction == "held"
        and any(person.id == person_id for person, role in view.people if role == "counterparty")
    )


def menu_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    action: str,
    values: list,
    place: list[str],
) -> layout.Keyboard:
    """NotFound for a menu the item no longer has."""
    directions = _REPEATING if follow_up_store.repeat_of(conn, user_id, item_id) else ledger.DIRECTIONS
    has_record = ledger.has_money_in(conn, user_id, item_id)
    if action == callbacks.MONEY_MENU and not has_record:
        if not offered_in(conn, user_id, item_id):
            raise NotFound
        return view_money_text.new_record_menu(item_id, directions, place)
    if not has_record:
        raise NotFound
    fields = fields_in(conn, user_id, item_id)
    if action == callbacks.FIELD_MENU:
        [field] = values
        if fields.get(field):
            return view_money_text.field_menu(item_id, field, place)
        raise NotFound
    can = ledger.changeable_in(conn, user_id, item_id)
    if action == callbacks.MONEY_MENU:
        way = ledger.balance_in(conn, user_id, item_id).direction
        entries = [
            (entry_type, view_money_text.entry_name(entry_type, way))
            for entry_type in ledger.entry_types_in(conn, user_id, item_id)
        ]
        return view_money_text.record_menu(
            item_id,
            place,
            entries,
            currency=can.currency,
            direction=can.direction,
            removable=can.removable,
            fields=list(fields.items()),
        )
    if action == callbacks.CURRENCY_MENU and can.currency:
        # The plural, as the name of the currency.
        currencies = [(code, names[-1].capitalize()) for code, names in words.load()["currencies"].items()]
        return view_money_text.currency_menu(item_id, currencies, place)
    if action == callbacks.DIRECTION_MENU and can.direction:
        return view_money_text.direction_menu(item_id, directions, place)
    raise NotFound


def apply_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    action: str,
    values: list,
    place: list[str],
) -> item_taps.Result:
    record = ledger.balance_in(conn, user_id, item_id) if ledger.has_money_in(conn, user_id, item_id) else None
    # An old «no record» menu never rewrites a record, and the other buttons need one.
    if (action == callbacks.NEW_MONEY) != (record is None):
        return item_taps.Result(layout.say("gone"))
    if action == callbacks.ASK_ENTRY:
        return _ask_entry(conn, user_id, item_id, values[0])
    if action == callbacks.REVERSE:
        return _reverse(conn, user_id, item_id, at, *values, place)
    if action in (callbacks.ASK_FIELD, callbacks.REMOVE_FIELD):
        if values[0] not in fields_in(conn, user_id, item_id):
            return item_taps.Result(layout.say("gone"))
        if action == callbacks.ASK_FIELD:
            return item_taps.Result(asks=(_question(conn, user_id, item_id, values[0]),))
        set_field_in(conn, user_id, item_id, at, values[0], None)
        return item_taps.Result()
    if action in PAYS:
        return _pay_above(conn, user_id, item_id, at, action, *values)
    try:
        # A change of currency reverses the principal before the database can refuse: it is all or nothing.
        with conn.transaction():
            match action:
                case callbacks.NEW_MONEY:
                    ledger.set_money_in(conn, user_id, item_id, at, values[0])
                case callbacks.SET_DIRECTION:
                    # Setting every field again would drop the total of an advance.
                    if values[0] != record.direction:
                        ledger.set_money_in(conn, user_id, item_id, at, values[0])
                case callbacks.SET_CURRENCY:
                    if values[0] != record.currency:
                        ledger.set_money_in(
                            conn, user_id, item_id, at, record.direction, values[0], record.agreed_total
                        )
                case _:
                    ledger.remove_money_in(conn, user_id, item_id, at)
    except HeldOpen as held:
        return item_taps.Result(notices=(item_taps.held_open_in(conn, user_id, held.item_id, place),))
    except ValueError:
        return item_taps.Result(view_money_text.say("refused"))
    return item_taps.Result()


def history_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    requested: int,
    place: list[str],
) -> tuple[str, layout.Keyboard]:
    """NotFound for an item with no money record."""
    if not ledger.has_money_in(conn, user_id, item_id):
        raise NotFound
    entries = [each for each in reversed(ledger.history_in(conn, user_id, item_id)) if each.entry_type != "reversal"]
    size = settings.registry.value(conn, user_id, screen_text.PAGE_SIZE_KEY)
    page = screen_text.page_of(max(requested, 1), len(entries), size)
    return view_money_text.history(
        item_id,
        item_taps.item_title(conn, user_id, item_id),
        entries[page.offset : page.offset + size],
        ledger.balance_in(conn, user_id, item_id).direction,
        place,
        page=page.number,
        pages=page.total,
        reversible=ledger.reversible_in(conn, user_id, item_id),
        this_year=at.astimezone(calendar_store.zone_of(conn, user_id)).year,
        moves=screen_text.moves(page, callbacks.VIEW_ACT, item_id, callbacks.HISTORY),
    )


def _reverse(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    entry_id: uuid.UUID,
    page: int,
    place: list[str],
) -> item_taps.Result:
    """«Anular» of an entry, and the history as it is then."""
    entry = next((each for each in ledger.history_in(conn, user_id, item_id) if each.id == entry_id), None)
    if entry is None or entry.entry_type == "reversal":
        return item_taps.Result(layout.say("gone"))
    if entry.reversed:
        return item_taps.Result(layout.say("already"))
    if not ledger.reversible_in(conn, user_id, item_id):
        return item_taps.Result(layout.say("gone"))
    toast = None
    try:
        ledger.reverse_in(conn, user_id, entry_id, at, f"tg:rev:{entry_id}")
    except AboveBalance:
        toast = view_money_text.say("cannot_reverse")
    return item_taps.Result(toast, screen=history_in(conn, user_id, at, item_id, page, place))


def offer_above_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, entry_type: str, amount: Decimal
) -> tuple[str, layout.Keyboard]:
    """What is offered for an `amount` above the balance. With the amount of the debt missing, nothing is."""
    if entry_type not in ledger.entry_types_in(conn, user_id, item_id):
        return view_money_text.say("unknown"), []
    record = ledger.balance_in(conn, user_id, item_id)
    revision = ledger.revision_in(conn, user_id, item_id)
    return view_money_text.above(
        item_id, entry_type, amount, record.outstanding, record.currency, record.direction, revision
    )


def _pay_above(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    action: str,
    entry_type: str,
    amount: Decimal,
    revision: int,
) -> item_taps.Result:
    """A button of an offer. `amount` is the one typed: «only the rest» records what is left, which is what the
    button showed while the revision is the same.
    """
    key = f"tg:above:{item_id}:{revision}"
    raising = action == callbacks.PAY_RAISE
    changed = view_money_text.say("changed")
    if paid := ledger.keyed_entry_in(conn, user_id, key):
        paid_type, paid_amount = paid
        raised = ledger.keyed_entry_in(conn, user_id, f"{key}:up") is not None
        same = paid_type == entry_type and raised == raising and (not raising or paid_amount == amount)
        return item_taps.Result(layout.say("already") if same else changed)
    if item_taps._state(conn, user_id, item_id) != "open":
        return item_taps.Result(layout.say("gone"))
    left = ledger.balance_in(conn, user_id, item_id).outstanding
    if ledger.revision_in(conn, user_id, item_id) != revision:
        # An amount that fits now is no longer a case of the offer: it is asked again.
        if amount <= left and entry_type in ledger.entry_types_in(conn, user_id, item_id):
            asked = _ask_entry(conn, user_id, item_id, entry_type)
            return item_taps.Result(changed, keyboard=[], asks=asked.asks)
        offer = offer_above_in(conn, user_id, item_id, entry_type, amount)
        return item_taps.Result(changed, screen=offer)
    if amount <= left or (raising and entry_type != "repayment") or (not raising and not left):
        return item_taps.Result(layout.say("gone"))
    if raising:
        ledger.pay_above_in(conn, user_id, item_id, at, amount, key)
    else:
        ledger.record_in(conn, user_id, item_id, at, entry_type, left, key)
    return item_taps.Result()


def question_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, subject: str) -> str:
    """The text that asks an amount: of an entry type or of a field. The item has a money record."""
    if subject in callbacks.FIELDS:
        what = view_money_text.say(view_money_text.FIELD_NAMES[subject])
    else:
        what = view_money_text.entry_name(subject, ledger.balance_in(conn, user_id, item_id).direction)
    title = item_taps.item_title(conn, user_id, item_id)
    return prompts.say("ask.money_amount", what=what, title=title)


def _ask_entry(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, entry_type: str) -> item_taps.Result:
    if entry_type not in ledger.entry_types_in(conn, user_id, item_id):
        return item_taps.Result(layout.say("gone"))
    return item_taps.Result(asks=(_question(conn, user_id, item_id, entry_type),))


def _question(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, subject: str) -> prompts.Question:
    asked = question_in(conn, user_id, item_id, subject)
    seen = asked_as_in(conn, user_id, item_id)
    return prompts.Question("money", asked, item_id=item_id, seen=seen, subject=subject)


def asked_as_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> int:
    """The record's direction and currency as a number a question keeps: its answer is good for those only."""
    record = ledger.balance_in(conn, user_id, item_id)
    return zlib.crc32(f"{record.direction}:{record.currency}".encode()) & _MAX_SEEN
