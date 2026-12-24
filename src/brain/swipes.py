"""What a swipe-reply to a reminder does: «listo» is its ✓, a date is a snooze, and other words go to its note.

The operation and the mark that the message was acted on are one transaction, so a repeat of its update has one
effect. A refusal or a question writes nothing and leaves no mark: a repeat is judged again.
"""

import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

import psycopg
from psycopg.rows import namedtuple_row

from brain import answers, callbacks, follow_up, item_taps, items, layout, messages, prompts, read_answers
from brain.db.session import as_user
from brain.outgoing import Outgoing, say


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
    swipe = _Swipe(
        conn,
        user_id,
        at,
        message["chat"]["id"],
        str(message["message_id"]),
        message["text"],
        datetime.fromtimestamp(message["date"], UTC),
    )
    with as_user(conn, user_id):
        acted = prompts.find_in(conn, user_id, swipe.message_id)
        # The same message again: the send failed after the commit, so it is only said again.
        if acted and acted.kind == prompts.HANDLED:
            return _again(swipe, acted.item_id, acted.id)
        line = _line(swipe, str(message["reply_to_message"]["message_id"]))
    if line is None:
        return None
    item_id, outbox_id = line
    if read_answers.is_done(swipe.text):
        return _act(swipe, item_id, outbox_id, lambda: _done(swipe, item_id))
    with as_user(conn, user_id):
        day, today = answers.read_day(conn, user_id, at, swipe.text, swipe.said_at)
    if day is None:
        # Words for the note, also of a closed item.
        return _on_item(swipe, item_id, lambda: _note(swipe, item_id))
    return _act(swipe, item_id, outbox_id, lambda: _snooze(swipe, item_id, day, today))


def _line(swipe: _Swipe, replied_id: str) -> tuple[uuid.UUID, uuid.UUID] | None:
    """The item and outbox row of the one line of the reminder replied to. A morning check has none."""
    sent_id = item_taps.sent_id_of(swipe.conn, swipe.user_id, replied_id)
    if not sent_id:
        return None
    lines = messages.of_sent(swipe.conn, swipe.user_id, sent_id, swipe.at).lines
    return (lines[0].item_id, lines[0].outbox_id) if len(lines) == 1 else None


def _act(swipe: _Swipe, item_id: uuid.UUID, outbox_id: uuid.UUID, operation) -> Outgoing:
    """`operation` under the item's lock, unless the reminder no longer applies."""

    def act() -> item_taps.Result:
        if refused := _refused(swipe, item_id, outbox_id):
            return item_taps.Result(layout.say(refused))
        return operation()

    return _on_item(swipe, item_id, act)


def _on_item(swipe: _Swipe, item_id: uuid.UUID, act) -> Outgoing:
    done = item_taps.on_item(swipe.conn, swipe.user_id, item_id, swipe.at, act)
    calls = [say(swipe.chat_id, done.toast)] if done.toast else []
    calls += [say(swipe.chat_id, *each) for each in done.follow_ups]
    return Outgoing(tuple(calls), redraw=done.redraw is not None, asks=done.asks)


def _refused(swipe: _Swipe, item_id: uuid.UUID, outbox_id: uuid.UUID) -> str | None:
    """The text that says why, so that an old reminder never touches the next occurrence."""
    conn, user_id = swipe.conn, swipe.user_id
    query = "SELECT state FROM item WHERE user_id = %s AND id = %s"
    state = conn.execute(query, [user_id, item_id]).fetchone()[0]
    if state != "open":
        return "already" if state == "done" else "gone"
    # Not the line's state: `below` hides `done`.
    with conn.cursor(row_factory=namedtuple_row) as cursor:
        row = cursor.execute(
            "SELECT o.item_id, o.scheduled_for, a.fired_at, f.skipped_at FROM outbox AS o"
            " JOIN follow_up_attempt AS a ON a.user_id = o.user_id AND a.id = o.attempt_id"
            " JOIN follow_up AS f ON f.user_id = o.user_id AND f.item_id = o.item_id"
            " WHERE o.user_id = %s AND o.id = %s",
            [user_id, outbox_id],
        ).fetchone()
    if messages.done_by(conn, user_id, row, row.fired_at):
        return "already"
    return "gone" if row.skipped_at and row.skipped_at >= row.fired_at else None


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
    kept = len(line)
    while not layout.fits(said):
        kept -= 1
        said = prompts.say("answer.noted", title=title, line=line[:kept] + "…")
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
