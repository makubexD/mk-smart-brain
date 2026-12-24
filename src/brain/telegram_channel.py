"""The `channel.Channel` of Telegram: lays a message out, sends it and reads what the Bot API answered."""

import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, date

import psycopg

from brain import layout, line_facts
from brain.bot_api import BotApi, Refused, Unreachable
from brain.calendar_store import zone_of
from brain.channel import Answer, Blocked, Message, Misconfigured, Rejected, Sent, Transient, Wait
from brain.db.session import as_user

DEFAULT_RETRY_AFTER_SECONDS = 30
_MISCONFIGURED = (401, 404)  # a wrong or revoked token

# The most that the buttons and lines of any item can need, to measure a message before its facts are read.
_LONGEST_FACTS = layout.Facts(
    count=999_999,
    revision=999_999,
    day=3_000_000,
    repeats=True,
    bill=False,
    turn_anchor=date.max,
    completion_id=uuid.UUID(int=2**128 - 1),
    closing=3_000_000,
    ticked=False,
)


class TelegramChannel:
    name = "telegram"

    def __init__(
        self, api: BotApi, open_conn: Callable[[], AbstractContextManager[psycopg.Connection]], timeout: float
    ) -> None:
        self._api = api
        self._open_conn = open_conn  # each call has its own connection, never the sender's transaction
        self._timeout = timeout

    def can_send(self, user_id: uuid.UUID) -> bool:
        with self._open_conn() as conn, as_user(conn, user_id):
            return _chat_id(conn, user_id) is not None

    def fits(self, message: Message) -> bool:
        items = {line.item_id: _LONGEST_FACTS for line in message.lines}
        counts = dict.fromkeys(items, _LONGEST_FACTS.count)
        text, _ = layout.render(message, items, counts, UTC)
        return layout.fits(text)

    def send(self, user_id: uuid.UUID, message: Message) -> Answer:
        return self._call("sendMessage", self._params(user_id, message))

    def edit(self, user_id: uuid.UUID, provider_message_id: str, message: Message) -> Answer:
        params = {**self._params(user_id, message), "message_id": int(provider_message_id)}
        return self._call("editMessageText", params, edited=provider_message_id)

    def _params(self, user_id: uuid.UUID, message: Message) -> dict:
        with self._open_conn() as conn, as_user(conn, user_id):
            chat_id = _chat_id(conn, user_id)
            zone = zone_of(conn, user_id)
            facts, tick_counts = line_facts.facts(conn, user_id, message)
        text, keyboard = layout.render(message, facts, tick_counts, zone)
        return {"chat_id": chat_id, "text": text, "reply_markup": {"inline_keyboard": keyboard}}

    def _call(self, method: str, params: dict, edited: str | None = None) -> Answer:
        """`edited` is the message an edit names; a send has none."""
        try:
            result = self._api.call(method, params, timeout=self._timeout)
        except Unreachable as error:
            return Transient(error.code)
        except Refused as error:
            if error.not_modified and edited:
                return Sent(edited)
            return _answer(error)
        return Sent(edited or str(result["message_id"]))


def _chat_id(conn: psycopg.Connection, user_id: uuid.UUID) -> str | None:
    query = "SELECT external_id FROM user_identity WHERE user_id = %s AND channel = 'telegram'"
    row = conn.execute(query, [user_id]).fetchone()
    return row[0] if row else None


def _answer(refused: Refused) -> Answer:
    if refused.code == 429:
        return Wait(refused.retry_after or DEFAULT_RETRY_AFTER_SECONDS)
    if refused.code == 403:
        return Blocked()
    if refused.code in _MISCONFIGURED:
        return Misconfigured(str(refused.code))
    return Rejected(str(refused.code))
