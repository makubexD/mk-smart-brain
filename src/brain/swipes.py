"""What a swipe-reply to a reminder does: «listo» is its ✓, a date is a snooze, and other words go to its note.
With several open items it first asks which, and the tap does that to the one picked.

The operation and the mark that the message was acted on are one transaction, so a repeat of its update has one
effect. A refusal or a question writes nothing and leaves no mark: a repeat is judged again.
"""

import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime

import psycopg
from psycopg.rows import namedtuple_row

from brain import (
    answers, callbacks, follow_up, follow_up_store, item_taps, items, layout, messages, prompts, read_answers,
)  # fmt: skip
from brain.channel import Line
from brain.db.session import as_user
from brain.outgoing import Call, Outgoing, say


@dataclass(frozen=True)
class _Swipe:
    """A reply of the user's own, not to a question."""

    conn: psycopg.Connection
    user_id: uuid.UUID
    at: datetime
    chat_id: int
    message_id: str
    text: str = field(repr=False)
    said_at: datetime  # its days are read from here

    @property
    def key(self) -> str:
        """The request key of what it writes."""
        return f"tg:reply:{self.chat_id}:{self.message_id}"


def reply(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, message: dict) -> Outgoing | None:
    """None when it is to be captured as any message."""
    swipe = _swipe(conn, user_id, at, message["chat"]["id"], message)
    with as_user(conn, user_id):
        # The same message again: the send failed after the commit, so it is only said again.
        if again := _repeated(swipe):
            return again
        lines = _lines(swipe, str(message["reply_to_message"]["message_id"]))
        open_lines = [line for line in lines if _state(swipe, line.item_id) == "open"]
    if not lines:
        return None
    if len(lines) == 1:
        return _apply(swipe, lines[0].item_id, lines[0].outbox_id)
    if len(open_lines) == 1:
        return _apply(swipe, open_lines[0].item_id, open_lines[0].outbox_id)
    if not open_lines and (refused := _closed_group(swipe, lines)):
        return Outgoing((say(swipe.chat_id, layout.say(refused)),))
    return _which(swipe, open_lines or lines)


def pick(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, question: dict, parts: list[str]) -> Outgoing:
    """The tap on «¿Para cuál?»: `question` is its message, which is edited to the answer. The words are those of the
    message it replies to.
    """
    gone = Outgoing(toast=layout.say("gone"))
    replied = question.get("reply_to_message", {})
    try:
        (outbox_id,) = (callbacks.to_id(part) for part in parts)
    except ValueError:
        return gone
    if "text" not in replied:
        return gone
    chat_id = question["chat"]["id"]
    swipe = _swipe(conn, user_id, at, chat_id, replied)
    with as_user(conn, user_id):
        # One effect for the message: a tap on another item shows what was done to the first.
        done = _repeated(swipe)
        query = "SELECT item_id FROM outbox WHERE user_id = %s AND id = %s AND item_id IS NOT NULL"
        row = conn.execute(query, [user_id, outbox_id]).fetchone()
    if not done:
        if not row:
            return gone
        done = _apply(swipe, row[0], outbox_id)
    return _into(done, chat_id, question["message_id"])


def _swipe(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, chat_id: int, message: dict) -> _Swipe:
    said_at = datetime.fromtimestamp(message["date"], UTC)
    return _Swipe(conn, user_id, at, chat_id, str(message["message_id"]), message["text"], said_at)


def _repeated(swipe: _Swipe) -> Outgoing | None:
    """What the message already did, if it did anything."""
    acted = prompts.find_in(swipe.conn, swipe.user_id, swipe.message_id)
    if acted and acted.kind == prompts.HANDLED:
        return _again(swipe, acted.item_id, acted.id)
    return None


def _lines(swipe: _Swipe, replied_id: str) -> tuple[Line, ...]:
    """The lines of the reminder replied to. A morning check and what is no reminder have none."""
    sent_id = item_taps.sent_id_of(swipe.conn, swipe.user_id, replied_id)
    return messages.of_sent(swipe.conn, swipe.user_id, sent_id, swipe.at).lines if sent_id else ()


def _apply(swipe: _Swipe, item_id: uuid.UUID, outbox_id: uuid.UUID) -> Outgoing:
    """What the words do to the item, `outbox_id` being its line in the reminder."""
    if read_answers.is_done(swipe.text):
        return _act(swipe, item_id, outbox_id, lambda: _done(swipe, item_id))
    day, today = _read_day(swipe)
    if day is None:
        # Words for the note, also of a closed item.
        return _on_item(swipe, item_id, lambda: _note(swipe, item_id))
    return _act(swipe, item_id, outbox_id, lambda: _snooze(swipe, item_id, day, today))


def _read_day(swipe: _Swipe) -> tuple[date | None, date]:
    with as_user(swipe.conn, swipe.user_id):
        return answers.read_day(swipe.conn, swipe.user_id, swipe.at, swipe.text, swipe.said_at)


def _closed_group(swipe: _Swipe, lines: tuple[Line, ...]) -> str | None:
    """The text that refuses a done word or a date when no item is open. Other words go to a note, so None."""
    if not read_answers.is_done(swipe.text) and _read_day(swipe)[0] is None:
        return None
    with as_user(swipe.conn, swipe.user_id):
        states = {_state(swipe, line.item_id) for line in lines}
    return "already" if states == {"done"} else "gone"


def _which(swipe: _Swipe, lines: tuple[Line, ...] | list[Line]) -> Outgoing:
    """Nothing is stored: the question replies to the message, so that the tap reads its words."""
    keyboard = [
        [{"text": line.title, "callback_data": callbacks.pack(callbacks.PICK_ITEM, line.outbox_id)}] for line in lines
    ]
    call = say(swipe.chat_id, prompts.say("answer.which"), keyboard)
    params = call.params | {"reply_parameters": {"message_id": int(swipe.message_id)}}
    return Outgoing((Call(call.method, params),))


def _into(done: Outgoing, chat_id: int, question_id: int) -> Outgoing:
    """`done` with its first message edited over the question, so that the buttons go."""
    params = {"chat_id": chat_id, "message_id": question_id}
    if done.calls:
        first, *rest = done.calls
        return replace(done, calls=(Call("editMessageText", first.params | params), *rest))
    # What was done only asks a question of its own.
    no_buttons = params | {"reply_markup": {"inline_keyboard": []}}
    return replace(done, calls=(Call("editMessageReplyMarkup", no_buttons),))


def _act(
    swipe: _Swipe, item_id: uuid.UUID, outbox_id: uuid.UUID, operation: Callable[[], item_taps.Result]
) -> Outgoing:
    """`operation` under the item's lock, unless the reminder no longer applies."""

    def act() -> item_taps.Result:
        if refused := _refused(swipe, item_id, outbox_id):
            return item_taps.Result(layout.say(refused))
        return operation()

    return _on_item(swipe, item_id, act)


def _on_item(swipe: _Swipe, item_id: uuid.UUID, act: Callable[[], item_taps.Result]) -> Outgoing:
    done = item_taps.on_item(swipe.conn, swipe.user_id, item_id, swipe.at, act)
    calls = [say(swipe.chat_id, done.toast)] if done.toast else []
    calls += [say(swipe.chat_id, *each) for each in done.follow_ups]
    return Outgoing(tuple(calls), redraw=done.redraw is not None, asks=done.asks)


def _refused(swipe: _Swipe, item_id: uuid.UUID, outbox_id: uuid.UUID) -> str | None:
    """The text that says why, so that an old reminder never touches the next occurrence."""
    conn, user_id = swipe.conn, swipe.user_id
    state = _state(swipe, item_id)
    if state != "open":
        return "already" if state == "done" else "gone"
    # Not the line's state: `below` hides `done`.
    with conn.cursor(row_factory=namedtuple_row) as cursor:
        row = cursor.execute(
            "SELECT o.item_id, o.scheduled_for, o.delivered_at, a.fired_at, f.skipped_at FROM outbox AS o"
            " JOIN follow_up_attempt AS a ON a.user_id = o.user_id AND a.id = o.attempt_id"
            " JOIN follow_up AS f ON f.user_id = o.user_id AND f.item_id = o.item_id"
            " WHERE o.user_id = %s AND o.id = %s",
            [user_id, outbox_id],
        ).fetchone()
    if messages.done_by(conn, user_id, row, row.fired_at):
        return "already"
    if row.skipped_at and row.skipped_at >= row.fired_at:
        return "gone"
    # A repeating item may have moved on with nothing recorded: the later reminder is the one to answer.
    repeats = follow_up_store.repeat_of(conn, user_id, item_id)
    return "gone" if repeats and messages.superseded(conn, user_id, item_id, row.delivered_at) else None


def _state(swipe: _Swipe, item_id: uuid.UUID) -> str:
    query = "SELECT state FROM item WHERE user_id = %s AND id = %s"
    return swipe.conn.execute(query, [swipe.user_id, item_id]).fetchone()[0]


def _done(swipe: _Swipe, item_id: uuid.UUID) -> item_taps.Result:
    result = item_taps.done_by_words(swipe.conn, swipe.user_id, item_id, swipe.at, swipe.key)
    # A refusal or a question wrote nothing.
    if result != item_taps.Result():
        return result
    _claim(swipe, item_id)
    return item_taps.Result(follow_ups=(_done_line(swipe, item_id, _completion(swipe)),))


def _snooze(swipe: _Swipe, item_id: uuid.UUID, day: date, today: date) -> item_taps.Result:
    conn, user_id = swipe.conn, swipe.user_id
    query = "SELECT snooze_revision FROM follow_up WHERE user_id = %s AND item_id = %s"
    (revision,) = conn.execute(query, [user_id, item_id]).fetchone()
    try:
        # A savepoint: an operation that refuses expects its caller to roll back.
        with conn.transaction():
            snoozed = follow_up.snooze_in(conn, user_id, item_id, swipe.at, "date", revision, day)
    except ValueError:
        # Today or a day gone by: another one is asked for.
        asked = prompts.say("ask.snooze_date", title=item_taps.item_title(conn, user_id, item_id))
        question = prompts.Question("snooze", asked, item_id=item_id, seen=revision)
        return item_taps.Result(asks=(question,))
    if not snoozed:
        return item_taps.Result(layout.say("gone"))
    _claim(swipe, item_id)
    lines = answers.snoozed_lines(conn, user_id, swipe.at, item_id, snoozed.revision, day, today)
    return item_taps.Result(follow_ups=tuple(lines))


def _note(swipe: _Swipe, item_id: uuid.UUID) -> item_taps.Result:
    conn, user_id = swipe.conn, swipe.user_id
    query = "SELECT note FROM item WHERE user_id = %s AND id = %s"
    (note,) = conn.execute(query, [user_id, item_id]).fetchone()
    line = _one_line(swipe.text)
    try:
        # A savepoint: an operation that refuses expects its caller to roll back.
        with conn.transaction():
            items.edit_in(conn, user_id, item_id, swipe.at, note=f"{note}\n{line}" if note else line)
    except ValueError:
        return item_taps.Result(prompts.say("answer.note_full"))
    mark_id = _claim(swipe, item_id)
    return item_taps.Result(follow_ups=(_noted_line(swipe, item_id, mark_id),))


def _one_line(text: str) -> str:
    """As the note stores it, so that the undo finds the same hash."""
    return unicodedata.normalize("NFC", " ".join(text.splitlines()).strip())


def _noted_line(swipe: _Swipe, item_id: uuid.UUID, mark_id: uuid.UUID) -> tuple[str, layout.Keyboard]:
    """What was added, cut if the message would not fit, with its undo."""
    line = _one_line(swipe.text)
    title = item_taps.item_title(swipe.conn, swipe.user_id, item_id)
    said = prompts.say("answer.noted", title=title, line=line)
    if not layout.fits(said):
        # Cut in one step: the stored line can be three times what one message holds.
        around = prompts.say("answer.noted", title=title, line="…")
        room = layout.MAX_TEXT_UTF16_UNITS - len(around.encode("utf-16-le")) // 2
        # `ignore` drops a half of a pair left at the end.
        cut = line.encode("utf-16-le")[: 2 * room].decode("utf-16-le", "ignore")
        said = prompts.say("answer.noted", title=title, line=cut + "…")
    data = callbacks.pack(callbacks.UNDO_NOTE, item_id, mark_id, item_taps.note_hash(line))
    return said, [[{"text": layout.say("undo"), "callback_data": data}]]


def _claim(swipe: _Swipe, item_id: uuid.UUID) -> uuid.UUID | None:
    return prompts.claim_in(swipe.conn, swipe.user_id, swipe.at, swipe.message_id, item_id)


def _completion(swipe: _Swipe) -> uuid.UUID | None:
    query = "SELECT id FROM completion WHERE user_id = %s AND request_key = %s"
    row = swipe.conn.execute(query, [swipe.user_id, swipe.key]).fetchone()
    return row[0] if row else None


def _done_line(swipe: _Swipe, item_id: uuid.UUID, completion_id: uuid.UUID) -> tuple[str, layout.Keyboard]:
    data = callbacks.pack(callbacks.UNDO_DONE, item_id, completion_id)
    return layout.say("state_done"), [[{"text": layout.say("undo"), "callback_data": data}]]


def _again(swipe: _Swipe, item_id: uuid.UUID, mark_id: uuid.UUID) -> Outgoing:
    """What the message did, said as the item stands."""
    conn, user_id = swipe.conn, swipe.user_id
    lines = []
    if read_answers.is_done(swipe.text):
        if completion_id := _completion(swipe):
            lines = [_done_line(swipe, item_id, completion_id)]
    else:
        day, today = answers.read_day(conn, user_id, swipe.at, swipe.text, swipe.said_at)
        if day is None:
            lines = [_noted_line(swipe, item_id, mark_id)]
        elif standing := follow_up.standing_snooze_in(conn, user_id, item_id, swipe.at):
            lines = answers.snoozed_lines(conn, user_id, swipe.at, item_id, standing.revision, day, today)
    lines = lines or [(layout.say("gone"), [])]
    return Outgoing(tuple(say(swipe.chat_id, *each) for each in lines), redraw=True)
