"""The buttons of an item's view. Pure: every button has the code `VIEW_ACT`, or `VIEW` to draw the view again."""

import uuid
from collections.abc import Sequence

from brain import callbacks, layout


def actions(item_id: uuid.UUID, state: str, done_count: int, undo: uuid.UUID | None) -> layout.Keyboard:
    """What can be done to the item as it is. `done_count` goes with «✓ Hecho», so that a double tap has one effect;
    `undo` is the completion that «Deshacer» takes back.
    """
    if state == "dropped":
        return [[_button("undo", item_id, callbacks.UNDO_DROP)]]
    rows = []
    if state == "open":
        done = _button("done", item_id, callbacks.DONE, done_count)
        rows.append([done, _button("drop", item_id, callbacks.DROP)])
    if undo:
        rows.append([_button("undo", item_id, callbacks.UNDO_DONE, undo)])
    return rows


def money_question(item_id: uuid.UUID, offered: layout.Keyboard, place: Sequence[str]) -> layout.Keyboard:
    """The choices of a reminder's question about money left, as choices of the view; «No cerrar» draws it again."""
    row = []
    for button in (button for offered_row in offered for button in offered_row):
        code, parts = callbacks.unpack(button["callback_data"])
        if code != callbacks.KEEP_OPEN:
            data = callbacks.pack(callbacks.VIEW_ACT, item_id, code, *parts[1:])
            row.append({"text": button["text"], "callback_data": data})
    back = callbacks.pack(callbacks.VIEW, item_id, *place)
    return [[*row, {"text": layout.say("not_close"), "callback_data": back}]]


def _button(name: str, item_id: uuid.UUID, action: str, *values: uuid.UUID | int) -> layout.Button:
    return {"text": layout.say(name), "callback_data": callbacks.pack(callbacks.VIEW_ACT, item_id, action, *values)}
