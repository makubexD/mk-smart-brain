"""The `money.*` texts and the money menus of a view. Pure: every button has the code `VIEW_ACT`, or `VIEW`."""

import uuid
from collections.abc import Sequence

from brain import callbacks, layout, replies
from brain.texts import texts

for _name in ("changed", "currency", "direction", "remove", "refused"):
    texts.declare(f"money.{_name}")
texts.declare("money.held_open", "name", "title")


def say(name: str, /, **values: object) -> str:
    return texts.render(f"money.{name}", **values)


def new_record_menu(item_id: uuid.UUID, directions: Sequence[str], place: Sequence[str]) -> layout.Keyboard:
    return [_directions(item_id, callbacks.NEW_MONEY, directions), [_back(item_id, place)]]


def record_menu(
    item_id: uuid.UUID, place: Sequence[str], *, currency: bool, direction: bool, removable: bool
) -> layout.Keyboard:
    """Only what the ledger would take is offered."""
    changes = []
    if currency:
        changes.append(_named(say("currency"), item_id, callbacks.CURRENCY_MENU))
    if direction:
        changes.append(_named(say("direction"), item_id, callbacks.DIRECTION_MENU))
    rows = [changes] if changes else []
    if removable:
        rows.append([_named(say("remove"), item_id, callbacks.REMOVE_MONEY)])
    return [*rows, [_back(item_id, place)]]


def currency_menu(
    item_id: uuid.UUID, currencies: Sequence[tuple[str, str]], place: Sequence[str]
) -> layout.Keyboard:
    """`currencies` are the code and what it is called."""
    row = [_named(name, item_id, callbacks.SET_CURRENCY, code) for code, name in currencies]
    return [row, [_back(item_id, place)]]


def direction_menu(item_id: uuid.UUID, directions: Sequence[str], place: Sequence[str]) -> layout.Keyboard:
    return [_directions(item_id, callbacks.SET_DIRECTION, directions), [_back(item_id, place)]]


def held_open(item_id: uuid.UUID, name: str, title: str, place: Sequence[str]) -> tuple[str, layout.Keyboard]:
    """What is said when `item_id` already holds the person's money, with the way to its view."""
    button = {"text": layout.short(title), "callback_data": callbacks.pack(callbacks.VIEW, item_id, *place)}
    return say("held_open", name=name, title=title), [[button]]


def _directions(item_id: uuid.UUID, action: str, directions: Sequence[str]) -> list[layout.Button]:
    return [_named(replies.say(f"choose_{way}"), item_id, action, way) for way in directions]


def _back(item_id: uuid.UUID, place: Sequence[str]) -> layout.Button:
    text = texts.render("screen.back")
    return {"text": text, "callback_data": callbacks.pack(callbacks.VIEW, item_id, *place)}


def _named(text: str, item_id: uuid.UUID, action: str, *values: str) -> layout.Button:
    return {"text": text, "callback_data": callbacks.pack(callbacks.VIEW_ACT, item_id, action, *values)}
