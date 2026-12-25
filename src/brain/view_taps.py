"""What a tap on an item's view does. It calls an operation of its module and holds no rule of its own.

A view button names the item, an action and up to two values; an action that a reminder has too is named by its code.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime

import psycopg

from brain import callbacks, item_taps, layout, ledger, line_facts, screens, view_edit_text
from brain.outgoing import Call, Outgoing, say

# What each value of an action is read with.
_VALUES: dict[str, tuple[Callable[[str], object], ...]] = {
    callbacks.DONE: (callbacks.to_int,),
    callbacks.DONE_PAID: (callbacks.to_int,),
    callbacks.DONE_FORGIVEN: (callbacks.to_int,),
    callbacks.UNDO_DONE: (callbacks.to_id,),
    callbacks.DROP: (),
    callbacks.DROP_KEEPING_BALANCE: (),
    callbacks.DROP_FORGIVING: (),
    callbacks.UNDO_DROP: (),
}
# The actions of a closed item; every other one needs it open.
_UNDOS = frozenset({callbacks.UNDO_DONE, callbacks.UNDO_DROP})
_DONES = {callbacks.DONE: None, callbacks.DONE_PAID: "paid", callbacks.DONE_FORGIVEN: "forgive"}
_DROPS = {callbacks.DROP: None, callbacks.DROP_KEEPING_BALANCE: "keep", callbacks.DROP_FORGIVING: "forgive"}


@dataclass(frozen=True)
class _Tap:
    conn: psycopg.Connection
    user_id: uuid.UUID
    at: datetime
    item_id: uuid.UUID
    action: str
    values: list


def tap(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, parts: list[str], message: dict
) -> Outgoing:
    """A tap that is stale or refused writes nothing and only says so."""
    gone = Outgoing(toast=layout.say("gone"))
    try:
        packed, action, *texts = parts
        item_id = callbacks.to_id(packed)
        values = [read(text) for read, text in zip(_VALUES[action], texts, strict=True)]
    except (KeyError, ValueError):
        return gone
    tapped = _Tap(conn, user_id, at, item_id, action, values)
    undo, title = None, None

    def act() -> item_taps.Result:
        nonlocal undo, title
        if action not in _UNDOS and item_taps._state(conn, user_id, item_id) != "open":
            return item_taps.Result(layout.say("gone"))
        before = _completions(tapped)
        result = _apply(tapped)
        # A done that leaves the item open, a repeating one, offers its undo on the view.
        if action in _DONES and item_taps._state(conn, user_id, item_id) == "open":
            undo = next(iter(_completions(tapped) - before), None)
        if _question_of(result):
            title = item_taps.item_title(conn, user_id, item_id)
        return result

    # Who waits for whom is locked before the item, as a drop takes the two.
    result = item_taps.on_item(conn, user_id, item_id, at, act, waits=action in _DROPS)
    # A second tap says so and leaves the view, with its «Deshacer», as the first one drew it.
    if result.toast in (layout.say("gone"), layout.say("already")):
        return Outgoing(toast=result.toast, redraw=result.redraw is not None)
    out = Outgoing(toast=result.toast, redraw=result.redraw is not None, asks=result.asks)
    # The amount of a bill is asked in words: the view stays as it is.
    if result.asks:
        return out
    return replace(out, calls=_calls(tapped, result, undo, title, message))


def _apply(tapped: _Tap) -> item_taps.Result:
    conn, user_id, item_id, at = tapped.conn, tapped.user_id, tapped.item_id, tapped.at
    match tapped.action:
        case callbacks.UNDO_DONE:
            ledger.undo_done_in(conn, user_id, item_id, tapped.values[0], at)
            return item_taps.Result()
        case callbacks.UNDO_DROP:
            undone = ledger.undo_drop_in(conn, user_id, item_id, at)
            return item_taps.Result() if undone else item_taps.Result(layout.say("gone"))
        case action if action in _DROPS:
            return item_taps._drop(conn, user_id, item_id, at, _DROPS[action])
        case action:
            return item_taps._done(conn, user_id, item_id, tapped.values[0], at, _DONES[action])


def _completions(tapped: _Tap) -> set[uuid.UUID]:
    """The standing completions of the item, not those of another user's."""
    query = "SELECT id FROM completion WHERE user_id = %s AND item_id = %s AND undone_at IS NULL"
    return {row[0] for row in tapped.conn.execute(query, [tapped.user_id, tapped.item_id])}


def _question_of(result: item_taps.Result) -> tuple[str, layout.Keyboard] | None:
    """The question about money left; any other message of a result has no buttons."""
    return next(((text, keyboard) for text, keyboard in result.follow_ups if keyboard), None)


def _calls(
    tapped: _Tap, result: item_taps.Result, undo: uuid.UUID | None, title: str | None, message: dict
) -> tuple[Call, ...]:
    """The view as it reads now, or the question in its place, then what else is said."""
    chat_id = message["chat"]["id"]
    # Telegram leaves the buttons out of a message it no longer gives.
    place = screens.place_in(message.get("reply_markup", {}).get("inline_keyboard", []))
    if question := _question_of(result):
        asked, offered = question
        text, keyboard = f"{title}\n{asked}", view_edit_text.money_question(tapped.item_id, offered, place)
    else:
        text, keyboard = screens.item_view(tapped.conn, tapped.user_id, tapped.at, tapped.item_id, place, undo)
    params = {"chat_id": chat_id, "message_id": message["message_id"], "text": text}
    edit = Call("editMessageText", params | {"reply_markup": {"inline_keyboard": keyboard}})
    return edit, *(say(chat_id, said) for said, buttons in result.follow_ups if not buttons)
