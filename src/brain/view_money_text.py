"""The `money.*` texts and the money menus of a view. Pure: every button has the code `VIEW_ACT`, or `VIEW`."""

import uuid
from collections.abc import Sequence
from decimal import Decimal

from brain import callbacks, layout, replies
from brain.texts import texts

for _name in (
    "currency", "direction", "remove", "refused", "up", "down", "forgiven", "forgave", "total", "usual",
    "other_amount",
    "principal_owe", "principal_owed", "principal_held", "principal_advance",
    "repayment_owe", "repayment_owed", "repayment_held", "repayment_advance",
):  # fmt: skip
    texts.declare(f"money.{_name}")
texts.declare("money.held_open", "name", "title")
texts.declare("money.usual_line", "sum")

# What the button and the question of each amount of the record are called.
FIELD_NAMES = dict(zip(callbacks.FIELDS, ("total", "usual"), strict=True))
# The entries that can ask for more than there is, as the buttons of the offer name them.
ABOVE_TYPES = {"r": "repayment", "w": "write_off", "d": "adjustment_down"}
_ABOVE_LETTERS = {entry_type: letter for letter, entry_type in ABOVE_TYPES.items()}


def say(name: str, /, **values: object) -> str:
    return texts.render(f"money.{name}", **values)


def entry_name(entry_type: str, direction: str) -> str:
    """What an entry is called on an item of `direction`, as «Pagué»."""
    match entry_type:
        case "principal" | "repayment":
            return say(f"{entry_type}_{direction}")
        case "adjustment_up":
            return say("up")
        case "adjustment_down":
            return say("down")
        case _:
            return say("forgiven" if direction == "owe" else "forgave")


def new_record_menu(item_id: uuid.UUID, directions: Sequence[str], place: Sequence[str]) -> layout.Keyboard:
    return [_directions(item_id, callbacks.NEW_MONEY, directions), [_back(item_id, place)]]


def record_menu(
    item_id: uuid.UUID,
    place: Sequence[str],
    entries: Sequence[tuple[str, str]],
    *,
    currency: bool,
    direction: bool,
    removable: bool,
    fields: Sequence[tuple[str, bool]] = (),
) -> layout.Keyboard:
    """Only what the ledger would take is offered. `entries` are the type and what it is called; those of the balance
    come first. `fields` are each amount of the record and whether it is set.
    """
    balance, other = [], []
    for entry_type, name in entries:
        row = balance if entry_type in ("principal", "repayment") else other
        row.append(_named(name, item_id, callbacks.ASK_ENTRY, entry_type))
    changes = []
    for field, is_set in fields:
        action = callbacks.FIELD_MENU if is_set else callbacks.ASK_FIELD
        changes.append(_named(say(FIELD_NAMES[field]), item_id, action, field))
    if currency:
        changes.append(_named(say("currency"), item_id, callbacks.CURRENCY_MENU))
    if direction:
        changes.append(_named(say("direction"), item_id, callbacks.DIRECTION_MENU))
    rows = [row for row in (balance, other, changes) if row]
    if removable:
        rows.append([_named(say("remove"), item_id, callbacks.REMOVE_MONEY)])
    return [*rows, [_back(item_id, place)]]


def field_menu(item_id: uuid.UUID, field: str, place: Sequence[str]) -> layout.Keyboard:
    """For an amount that is set."""
    row = [
        _named(texts.render("edit.change"), item_id, callbacks.ASK_FIELD, field),
        _named(texts.render("edit.remove"), item_id, callbacks.REMOVE_FIELD, field),
    ]
    return [row, [_back(item_id, place)]]


def currency_menu(
    item_id: uuid.UUID, currencies: Sequence[tuple[str, str]], place: Sequence[str]
) -> layout.Keyboard:
    """`currencies` are the code and what it is called."""
    row = [_named(name, item_id, callbacks.SET_CURRENCY, code) for code, name in currencies]
    return [row, [_back(item_id, place)]]


def direction_menu(item_id: uuid.UUID, directions: Sequence[str], place: Sequence[str]) -> layout.Keyboard:
    return [_directions(item_id, callbacks.SET_DIRECTION, directions), [_back(item_id, place)]]


def above(
    item_id: uuid.UUID,
    entry_type: str,
    amount: Decimal,
    left: Decimal,
    currency: str,
    direction: str,
    revision: int,
) -> tuple[str, layout.Keyboard]:
    """What is offered for an `amount` above what is `left`. Only a payment of a debt can raise it."""
    values = (_ABOVE_LETTERS[entry_type], int(amount * 100), str(revision))
    rest = callbacks.pack(callbacks.VIEW_ACT, item_id, callbacks.PAY_REST, *values)
    raised = None
    if entry_type == "repayment" and direction in ("owe", "owed"):
        raised = callbacks.pack(callbacks.VIEW_ACT, item_id, callbacks.PAY_RAISE, *values)
    # «No anotar» writes nothing: it only takes the buttons off.
    skip = callbacks.pack(callbacks.KEEP_OPEN, item_id)
    return replies.money_above(amount, left, currency, rest, raised, skip)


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
