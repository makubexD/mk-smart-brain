"""What a money tap on a view does. It calls `ledger` and holds no rule of its own."""

import uuid
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal

import psycopg

from brain import callbacks, follow_up_store, item_taps, layout, ledger, prompts, view_money_text, views, words
from brain.errors import HeldOpen, NotFound

# The directions a repeating item takes: each of its dates is money that goes one way or the other.
_REPEATING = ("owe", "owed")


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


def _cents(text: str) -> Decimal:
    # An amount is below 10^14, so its cents are 16 digits at most.
    if len(text) > 16:
        raise ValueError("too many digits")
    return Decimal(callbacks.to_int(text)) / 100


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
    callbacks.PAY_REST: (_above_type, _cents, callbacks.to_int),
    callbacks.PAY_RAISE: (_above_type, _cents, callbacks.to_int),
}
# The buttons of an offer. They look for what they wrote before they ask for an open item: a raise closes it.
PAYS = frozenset({callbacks.PAY_REST, callbacks.PAY_RAISE})
# The actions that only change the buttons under the view.
MENUS = frozenset(
    {callbacks.MONEY_MENU, callbacks.CURRENCY_MENU, callbacks.DIRECTION_MENU, callbacks.FIELD_MENU}
)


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
            item_id, place, entries, currency=can.currency, direction=can.direction, removable=can.removable,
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
        return item_taps.Result(notices=(_held_open(conn, user_id, held.item_id, place),))
    except ValueError:
        return item_taps.Result(view_money_text.say("refused"))
    return item_taps.Result()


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


def _ask_entry(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, entry_type: str
) -> item_taps.Result:
    if entry_type not in ledger.entry_types_in(conn, user_id, item_id):
        return item_taps.Result(layout.say("gone"))
    return item_taps.Result(asks=(_question(conn, user_id, item_id, entry_type),))


def _question(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, subject: str
) -> prompts.Question:
    asked = question_in(conn, user_id, item_id, subject)
    return prompts.Question("money", asked, item_id=item_id, subject=subject)


def _held_open(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, place: list[str]
) -> tuple[str, layout.Keyboard]:
    view = views.get_in(conn, user_id, item_id)
    [name] = [person.name for person, role in view.people if role == "counterparty"]
    return view_money_text.held_open(item_id, name, view.item.title, place)
