"""The `bot_prompt` table, and a question to be asked. Each function runs inside the caller's `as_user`."""

import uuid
from dataclasses import dataclass, field
from datetime import datetime

import psycopg
from psycopg.rows import class_row

from brain import words
from brain.texts import texts

# A swipe-reply or a picked item the bot acted on, so that a repeat of its update has one effect.
HANDLED = "handled"
# The subject of a question asked from an item's view: its answer shows the view.
VIEW_SUBJECT = "view"
# The subject of a date asked from the bot's own keep-or-drop message: cancelling it asks that again.
KEEP_OR_DROP_SUBJECT = "keep_or_drop"
_COLUMNS = (
    "id, kind, item_id, part_id, sent_message_id, outbox_id, seen, subject, trip_id, created_at, used_at,"
    " answer_message_id"
)

# Every question and every reply to an answer, with its placeholders. Here so that whoever asks has them.
_KEYS = {
    "ask.title": ("title",), "ask.again": ("question",),
    "ask.cancellable": ("question", "word"), "answer.answered": (), "answer.title": ("title",),
    "ask.snooze_date": ("title",), "ask.snooze_all_date": (), "answer.snoozed": ("day",),
    "ask.new_date": ("title",), "answer.moved": ("day", "old"), "answer.moved_new": ("day",),
    "ask.trip": (), "ask.pay_day": (), "ask.amount": ("title",), "ask.money_amount": ("what", "title"),
    "ask.note": ("title",), "ask.date": ("title",), "ask.new_name": (), "ask.held_name": (),
    "answer.noted": ("title", "line"), "answer.note_removed": (), "answer.note_full": (), "answer.which": (),
    "answer.not_snoozed": ("titles",), "answer.cancelled": (), "answer.cancel_words": (),
}  # fmt: skip
for _name, _placeholders in _KEYS.items():
    texts.declare(_name, *_placeholders)


@dataclass(frozen=True)
class Prompt:
    """A row as it is saved."""

    id: uuid.UUID
    kind: str
    item_id: uuid.UUID | None
    part_id: uuid.UUID | None
    sent_message_id: uuid.UUID | None
    outbox_id: uuid.UUID | None
    seen: int | None
    subject: str | None
    trip_id: uuid.UUID | None
    created_at: datetime
    used_at: datetime | None
    answer_message_id: str | None


@dataclass(frozen=True)
class Question:
    """A question to send: its text, and what its row will keep."""

    kind: str
    text: str = field(repr=False)
    item_id: uuid.UUID | None = None
    part_id: uuid.UUID | None = None
    sent_message_id: uuid.UUID | None = None
    outbox_id: uuid.UUID | None = None
    seen: int | None = None
    subject: str | None = None
    trip_id: uuid.UUID | None = None


def say(key: str, /, **values: object) -> str:
    return texts.render(key, **values)


def hinted(question: str) -> str:
    """The question as it is sent, saying how to close it."""
    word = say("answer.cancel_words").split(",")[0].strip()
    return say("ask.cancellable", question=question, word=word)


def is_cancel(text: str) -> bool:
    """Whether the text is one of the words that close a question, with no more than its punctuation."""
    said = {words.fold(word).strip() for word in say("answer.cancel_words").split(",")}
    return words.fold(text).strip(" .!¡") in said


def add_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    message_id: str,
    kind: str,
    *,
    item_id: uuid.UUID | None = None,
    part_id: uuid.UUID | None = None,
    sent_message_id: uuid.UUID | None = None,
    outbox_id: uuid.UUID | None = None,
    seen: int | None = None,
    subject: str | None = None,
    trip_id: uuid.UUID | None = None,
) -> None:
    """Save the question sent as `message_id`."""
    query = (
        "INSERT INTO bot_prompt (id, user_id, provider_message_id, kind, item_id, part_id, sent_message_id,"
        " outbox_id, seen, subject, trip_id, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
    )
    refs = [item_id, part_id, sent_message_id, outbox_id, seen, subject, trip_id]
    conn.execute(query, [uuid.uuid4(), user_id, message_id, kind, *refs, at])


def kind_in(conn: psycopg.Connection, user_id: uuid.UUID, message_id: str) -> str | None:
    """The kind of a chat message's row, with no lock: for a lock that must be taken before the row's."""
    query = "SELECT kind FROM bot_prompt WHERE user_id = %s AND provider_message_id = %s"
    row = conn.execute(query, [user_id, message_id]).fetchone()
    return row[0] if row else None


def find_in(conn: psycopg.Connection, user_id: uuid.UUID, message_id: str) -> Prompt | None:
    """The row of a chat message, locked for the transaction."""
    return _one(conn, user_id, "provider_message_id", message_id)


def get_in(conn: psycopg.Connection, user_id: uuid.UUID, prompt_id: uuid.UUID) -> Prompt | None:
    """The row of an id, locked for the transaction."""
    return _one(conn, user_id, "id", prompt_id)


def use_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    prompt_id: uuid.UUID,
    at: datetime,
    answer_message_id: str | None = None,
) -> None:
    query = "UPDATE bot_prompt SET used_at = %s, answer_message_id = %s WHERE user_id = %s AND id = %s"
    conn.execute(query, [at, answer_message_id, user_id, prompt_id])


def claim_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, message_id: str, item_id: uuid.UUID
) -> uuid.UUID | None:
    """Keep that `message_id` acted on `item_id`: the new row's id, or None if the message is already there."""
    query = (
        "INSERT INTO bot_prompt (id, user_id, provider_message_id, kind, item_id, created_at)"
        " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (user_id, provider_message_id) DO NOTHING RETURNING id"
    )
    row = conn.execute(query, [uuid.uuid4(), user_id, message_id, HANDLED, item_id, at]).fetchone()
    return row[0] if row else None


def _one(conn: psycopg.Connection, user_id: uuid.UUID, column: str, value: str | uuid.UUID) -> Prompt | None:
    """`column` is one of this module's own names, never a caller's."""
    query = f"SELECT {_COLUMNS} FROM bot_prompt WHERE user_id = %s AND {column} = %s FOR UPDATE"  # noqa: S608  column names written in this module
    with conn.cursor(row_factory=class_row(Prompt)) as cursor:
        return cursor.execute(query, [user_id, value]).fetchone()
