"""The buttons of reminders: done, snooze and their undo. Each calls an operation of its module and holds no rule
of its own.
"""

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

import psycopg

from brain import (
    callbacks, follow_up, layout, ledger, line_facts, messages, outbox_store, replies, settings, states,
)  # fmt: skip
from brain.db.session import as_user
from brain.errors import HasBalance, NotFound

_REST = {callbacks.DONE_PAID: "paid", callbacks.DONE_FORGIVEN: "forgive"}
_CHOICES = {callbacks.SNOOZE_HOUR: "hour", callbacks.SNOOZE_LATER: "later", callbacks.SNOOZE_TOMORROW: "tomorrow"}
# What each part of a code is read with.
_PARTS = {
    callbacks.DONE: (callbacks.to_id, callbacks.to_int),
    callbacks.DONE_PAID: (callbacks.to_id, callbacks.to_int),
    callbacks.DONE_FORGIVEN: (callbacks.to_id, callbacks.to_int),
    callbacks.UNDO_DONE: (callbacks.to_id, callbacks.to_id),
    callbacks.KEEP_OPEN: (callbacks.to_id,),
    callbacks.SNOOZE: (callbacks.to_id, _CHOICES.__getitem__, callbacks.to_int),
    callbacks.UNDO_SNOOZE: (callbacks.to_id, callbacks.to_int),
    callbacks.SHOW_SNOOZE_ALL: (),
    callbacks.SNOOZE_ALL: (_CHOICES.__getitem__,),
}
CODES = frozenset(_PARTS)
# The buttons of the question about money left: a tap on one takes them all off their message.
_MONEY_CODES = frozenset({*_REST, callbacks.KEEP_OPEN})


@dataclass(frozen=True)
class Result:
    toast: str | None = None
    redraw: uuid.UUID | None = None  # an item whose message was marked for editing
    follow_ups: tuple[tuple[str, layout.Keyboard], ...] = ()  # messages to send
    keyboard: layout.Keyboard | None = None  # what the buttons of the tapped message become; empty takes them off


def tap(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    code: str,
    parts: Sequence[str],
    message_id: str = "",
) -> Result:
    """A tap that is refused writes nothing and still has the message drawn again. `message_id` is the chat's id of
    the tapped message.
    """
    gone = Result(layout.say("gone"))
    try:
        values = [read(part) for read, part in zip(_PARTS[code], parts, strict=True)]
    except (KeyError, ValueError):
        return gone
    match code:
        case callbacks.SHOW_SNOOZE_ALL:
            with as_user(conn, user_id):
                offered = follow_up.snooze_choices_in(conn, user_id, at)
            return Result(keyboard=layout.snooze_all_options(offered))
        case callbacks.SNOOZE_ALL:
            return _snooze_all(conn, user_id, at, values[0], message_id)
        case callbacks.KEEP_OPEN:
            return Result(keyboard=[])

    item_id = values[0]

    def act() -> Result:
        match code:
            case callbacks.UNDO_DONE:
                ledger.undo_done_in(conn, user_id, item_id, values[1], at)
                return Result()
            case callbacks.SNOOZE:
                return _snooze(conn, user_id, item_id, at, values[1], values[2])
            case callbacks.UNDO_SNOOZE:
                return _undo_snooze(conn, user_id, item_id, at, values[1])
            case _:
                return _done(conn, user_id, item_id, values[1], at, _REST.get(code))

    result = _on_item(conn, user_id, item_id, at, act)
    if code in _MONEY_CODES:
        return Result(result.toast, result.redraw, result.follow_ups, [])
    return result


def _on_item(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, act: Callable[[], Result]
) -> Result:
    """One transaction: `act` under the item's lock, then its message marked for editing."""
    with as_user(conn, user_id):
        try:
            # Before anything is read of the item, and outside the savepoint of a refused call.
            states.lock_item(conn, user_id, item_id)
            result = act()
        except (ValueError, NotFound):
            result = Result(layout.say("gone"))
        # Last, as `outbox` rows are locked last. It finds nothing for another user's item.
        outbox_store.mark_stale(conn, user_id, [item_id], at)
    return Result(result.toast, item_id, result.follow_ups)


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
        return Result(follow_ups=(_money_question(conn, user_id, item_id, count, error),))
    if done is None:
        state = conn.execute("SELECT state FROM item WHERE user_id = %s AND id = %s", [user_id, item_id]).fetchone()
        return already if state[0] == "done" else Result(layout.say("gone"))
    if not done.new:
        return already
    if not left:
        return Result()
    number, name = replies.money_words(left.outstanding, left.currency)
    return Result(layout.say("recorded", amount=number, currency=name))


def _snooze(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    choice: str,
    revision: int,
) -> Result:
    # «Más tarde» stops being offered as the day ends.
    if choice not in follow_up.snooze_choices_in(conn, user_id, at):
        return Result(layout.say("gone"))
    snoozed = follow_up.snooze_in(conn, user_id, item_id, at, choice, revision)
    toast = None
    if not snoozed:
        snoozed = follow_up.standing_snooze_in(conn, user_id, item_id, at)
        if not snoozed:
            return Result(layout.say("gone"))
        toast = layout.say("state_snoozed")
    asked = (_question(conn, user_id, item_id, snoozed.revision),) if snoozed.ask else ()
    return Result(toast, follow_ups=asked)


def _undo_snooze(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, revision: int
) -> Result:
    query = "SELECT snooze_count FROM follow_up WHERE user_id = %s AND item_id = %s"
    row = conn.execute(query, [user_id, item_id]).fetchone()
    # The pause before is not kept: undoing a second snooze leaves the item not snoozed.
    before = follow_up.Snoozed(None, max((row[0] if row else 0) - 1, 0), revision, False)
    if not follow_up.undo_snooze_in(conn, user_id, item_id, at, before):
        return Result(layout.say("gone"))
    return Result()


def _snooze_all(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, choice: str, message_id: str) -> Result:
    """Every line of the tapped message still live, each in a transaction of its own, as an edit of the message
    locks the same `outbox` rows.
    """
    gone = Result(layout.say("gone"))
    with as_user(conn, user_id):
        if choice not in follow_up.snooze_choices_in(conn, user_id, at):
            return gone
        query = "SELECT id FROM sent_message WHERE user_id = %s AND channel = 'telegram' AND provider_message_id = %s"
        sent = conn.execute(query, [user_id, message_id]).fetchone()
        if not sent:
            return gone
        lines = messages.of_sent(conn, user_id, sent[0], at).lines
    query = "SELECT snooze_revision FROM follow_up WHERE user_id = %s AND item_id = %s"
    done = []
    for item_id in [line.item_id for line in lines if line.state == "live"]:

        def act() -> Result:
            (revision,) = conn.execute(query, [user_id, item_id]).fetchone()
            return _snooze(conn, user_id, item_id, at, choice, revision)

        done.append(_on_item(conn, user_id, item_id, at, act))
    if not done:
        return gone
    return Result(redraw=done[0].redraw, follow_ups=tuple(each for result in done for each in result.follow_ups))


def _question(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, revision: int
) -> tuple[str, layout.Keyboard]:
    """Keep or drop, as the line of a question reads."""
    query = "SELECT title FROM item WHERE user_id = %s AND id = %s"
    (title,) = conn.execute(query, [user_id, item_id]).fetchone()
    limit = settings.registry.value(conn, user_id, "line_max_chars")
    if len(title) > limit:
        title = title[: limit - 1] + "…"
    buttons = [_button("keep", callbacks.KEEP, item_id, revision), _button("drop", callbacks.DROP, item_id)]
    return f"{title}\n{layout.say('ask')}", [buttons]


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
