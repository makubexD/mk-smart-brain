"""What a reply to one of the bot's questions does. It calls an operation of its module and holds no rule of its own.

An answer and whether it was used are one transaction, so a question is answered once.
"""

import uuid
from datetime import datetime

import psycopg

from brain import item_taps, items, layout, outbox_store, prompts, states
from brain.db.session import as_user
from brain.errors import NotFound
from brain.outgoing import Outgoing, say


def reply(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, message: dict) -> Outgoing | None:
    """None when the message it replies to is no question."""
    chat_id, message_id = message["chat"]["id"], str(message["message_id"])
    with as_user(conn, user_id):
        prompt = prompts.find_in(conn, user_id, str(message["reply_to_message"]["message_id"]))
        if prompt is None or prompt.kind not in _KINDS:
            return None
        apply, rebuild = _KINDS[prompt.kind]
        if prompt.used_at:
            # The same message again: the send failed after the commit, so it is said again.
            if prompt.answer_message_id == message_id:
                return rebuild(conn, user_id, chat_id, prompt)
            return Outgoing((say(chat_id, prompts.say("answer.answered")),))
        try:
            # A savepoint: an operation that refuses expects its caller to roll back.
            with conn.transaction():
                answered = apply(conn, user_id, at, chat_id, prompt, message["text"])
        except ValueError:
            return _again(conn, user_id, prompt)
        except NotFound:
            answered = None
        if answered is None:
            return Outgoing((say(chat_id, layout.say("gone")),))
        prompts.use_in(conn, user_id, prompt.id, at, message_id)
        return answered


def _again(conn: psycopg.Connection, user_id: uuid.UUID, prompt: prompts.Prompt) -> Outgoing:
    """The same question, which stays open."""
    title = item_taps._title(conn, user_id, prompt.item_id)
    question = prompts.say("ask.again", question=prompts.say(f"ask.{prompt.kind}", title=title))
    asked = prompts.Question(
        prompt.kind,
        question,
        item_id=prompt.item_id,
        part_id=prompt.part_id,
        sent_message_id=prompt.sent_message_id,
        outbox_id=prompt.outbox_id,
        seen=prompt.seen,
    )
    return Outgoing(asks=(asked,))


def _title_apply(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    chat_id: int,
    prompt: prompts.Prompt,
    text: str,
) -> Outgoing | None:
    """None, with nothing written, if the item is gone or closed."""
    states.lock_item(conn, user_id, prompt.item_id)
    query = "SELECT state FROM item WHERE user_id = %s AND id = %s"
    if conn.execute(query, [user_id, prompt.item_id]).fetchone()[0] != "open":
        return None
    items.edit_in(conn, user_id, prompt.item_id, at, title=text)
    # Last, as `outbox` rows are locked last.
    outbox_store.mark_stale(conn, user_id, [prompt.item_id], at)
    return _title_said(conn, user_id, chat_id, prompt)


def _title_said(
    conn: psycopg.Connection, user_id: uuid.UUID, chat_id: int, prompt: prompts.Prompt
) -> Outgoing:
    title = item_taps._title(conn, user_id, prompt.item_id)
    return Outgoing((say(chat_id, prompts.say("answer.title", title=title)),), redraw=True)


# What each kind of question does with an answer, and how its reply is built again.
_KINDS = {"title": (_title_apply, _title_said)}
