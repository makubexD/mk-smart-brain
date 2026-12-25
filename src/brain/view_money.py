"""What a money tap on a view does. It calls `ledger` and holds no rule of its own."""

import uuid
from collections.abc import Callable
from datetime import datetime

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
}
# The actions that only change the buttons under the view.
MENUS = frozenset({callbacks.MONEY_MENU, callbacks.CURRENCY_MENU, callbacks.DIRECTION_MENU})


def offered_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    """Whether the view has «Dinero»: an item that repeats from when it is done can have no record."""
    if ledger.has_money_in(conn, user_id, item_id):
        return True
    repeat = follow_up_store.repeat_of(conn, user_id, item_id)
    return repeat is None or repeat.repeat_from != "done"


def menu_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, action: str, place: list[str]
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
    can = ledger.changeable_in(conn, user_id, item_id)
    if action == callbacks.MONEY_MENU:
        way = ledger.balance_in(conn, user_id, item_id).direction
        entries = [
            (entry_type, view_money_text.entry_name(entry_type, way))
            for entry_type in ledger.entry_types_in(conn, user_id, item_id)
        ]
        return view_money_text.record_menu(
            item_id, place, entries, currency=can.currency, direction=can.direction, removable=can.removable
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


def question_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, entry_type: str) -> str:
    """The text that asks the amount of an entry. The item has a money record."""
    what = view_money_text.entry_name(entry_type, ledger.balance_in(conn, user_id, item_id).direction)
    title = item_taps.item_title(conn, user_id, item_id)
    return prompts.say("ask.money_amount", what=what, title=title)


def _ask_entry(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, entry_type: str
) -> item_taps.Result:
    if entry_type not in ledger.entry_types_in(conn, user_id, item_id):
        return item_taps.Result(layout.say("gone"))
    asked = question_in(conn, user_id, item_id, entry_type)
    return item_taps.Result(asks=(prompts.Question("money", asked, item_id=item_id, subject=entry_type),))


def _held_open(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, place: list[str]
) -> tuple[str, layout.Keyboard]:
    view = views.get_in(conn, user_id, item_id)
    [name] = [person.name for person, role in view.people if role == "counterparty"]
    return view_money_text.held_open(item_id, name, view.item.title, place)
