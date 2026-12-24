"""The buttons of reminders: done and its undo. Each calls an operation of its module and holds no rule of its own."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import psycopg

from brain import callbacks, layout, ledger, line_facts, outbox_store, replies, states
from brain.db.session import as_user
from brain.errors import HasBalance, NotFound

_REST = {callbacks.DONE_PAID: "paid", callbacks.DONE_FORGIVEN: "forgive"}
# The parts each code takes.
_PARTS = {
    callbacks.DONE: 2,
    callbacks.DONE_PAID: 2,
    callbacks.DONE_FORGIVEN: 2,
    callbacks.UNDO_DONE: 2,
    callbacks.KEEP_OPEN: 1,
}
CODES = frozenset(_PARTS)
# The buttons of the question about money left: a tap on one takes them all off their message.
MONEY_CODES = frozenset({*_REST, callbacks.KEEP_OPEN})


@dataclass(frozen=True)
class Result:
    toast: str | None = None
    redraw: uuid.UUID | None = None  # the item whose message was marked for editing
    follow_up_message: tuple[str, layout.Keyboard] | None = None


def tap(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, code: str, parts: Sequence[str]
) -> Result:
    """One transaction. A tap that is refused writes nothing and still has the message drawn again."""
    gone = Result(layout.say("gone"))
    try:
        if len(parts) != _PARTS[code]:
            return gone
        item_id = callbacks.to_id(parts[0])
        completion_id = callbacks.to_id(parts[1]) if code == callbacks.UNDO_DONE else None
        count = callbacks.to_int(parts[1]) if code == callbacks.DONE or code in _REST else None
    except (KeyError, ValueError):
        return gone
    if code == callbacks.KEEP_OPEN:
        return Result()
    with as_user(conn, user_id):
        try:
            # Before anything is read of the item, and outside the savepoint of a refused call.
            states.lock_item(conn, user_id, item_id)
            if code == callbacks.UNDO_DONE:
                ledger.undo_done_in(conn, user_id, item_id, completion_id, at)
                result = Result()
            else:
                result = _done(conn, user_id, item_id, count, at, _REST.get(code))
        except (ValueError, NotFound):
            result = gone
        # Last, as `outbox` rows are locked last. It finds nothing for another user's item.
        outbox_store.mark_stale(conn, user_id, [item_id], at)
    return Result(result.toast, item_id, result.follow_up_message)


def _done(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, count: int, at: datetime, rest: str | None
) -> Result:
    # A repeating bill needs the amount of this time, which no button asks yet.
    if line_facts.is_bill(conn, user_id, item_id):
        return Result(layout.say("gone"))
    already = Result(layout.say("already"))
    if line_facts.done_count(conn, user_id, item_id) != count:
        return already
    # Read before the done, which closes the balance it records.
    left = ledger.balance_in(conn, user_id, item_id) if rest else None
    try:
        done = ledger.done_in(conn, user_id, item_id, f"tg:done:{item_id}:{count}", at, rest=rest)
    except HasBalance as error:
        return Result(follow_up_message=_money_question(conn, user_id, item_id, count, error))
    if done is None:
        state = conn.execute("SELECT state FROM item WHERE user_id = %s AND id = %s", [user_id, item_id]).fetchone()
        return already if state[0] == "done" else Result(layout.say("gone"))
    if not done.new:
        return already
    if not left:
        return Result()
    number, name = replies.money_words(left.outstanding, left.currency)
    return Result(layout.say("recorded", amount=number, currency=name))


def _money_question(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, count: int, error: HasBalance
) -> tuple[str, layout.Keyboard]:
    direction = ledger.balance_in(conn, user_id, item_id).direction
    held = direction == "held"
    buttons = [_button("returned" if held else "paid", callbacks.DONE_PAID, item_id, count)]
    # Money held for someone is not forgiven.
    if not held:
        forgiven = "forgave" if direction == "owed" else "forgiven"
        buttons.append(_button(forgiven, callbacks.DONE_FORGIVEN, item_id, count))
    buttons.append(_button("not_close", callbacks.KEEP_OPEN, item_id))
    number, name = replies.money_words(error.left, error.currency)
    return layout.say("money_left", amount=number, currency=name), [buttons]


def _button(name: str, code: str, *parts: uuid.UUID | int) -> layout.Button:
    return {"text": layout.say(name), "callback_data": callbacks.pack(code, *parts)}
