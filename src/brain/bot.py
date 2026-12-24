"""The update loop: who sent an update, which handler it goes to, and when it is confirmed.

It holds no rules. A handler writes through its module, commits, and returns what to send. Logs carry ids, codes and
error types only.
"""

import logging
import time
import uuid
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Protocol

import psycopg

from brain import accounts, channel, layout
from brain.bot_api import BAD_TOKEN_CODES, DEFAULT_RETRY_AFTER_SECONDS, BotApi, Refused, Unreachable
from brain.clock import Clock
from brain.db.session import as_user

log = logging.getLogger(__name__)

_CHANNEL = "telegram"
_TOO_MANY = 429
_KINDS = ("message", "callback_query")
# `getUpdates` answers after the long poll, so its HTTP timeout is this much longer.
_POLL_MARGIN_SECONDS = 10
_FIRST_BACKOFF_SECONDS, _MAX_BACKOFF_SECONDS = 1, 60
# Far more than one batch of `getUpdates` holds.
_REMEMBERED_UPDATES = 1000


@dataclass(frozen=True)
class Config:
    long_poll_seconds: float
    update_tries: int
    send_timeout_seconds: float


@dataclass(frozen=True)
class Call:
    """One call to the Bot API."""

    method: str
    params: dict


@dataclass(frozen=True)
class Outgoing:
    calls: tuple[Call, ...] = ()
    toast: str | None = None  # the answer to a tap


class Handlers(Protocol):
    def message(self, conn: psycopg.Connection, user_id: uuid.UUID, message: dict) -> Outgoing: ...

    def tap(self, conn: psycopg.Connection, user_id: uuid.UUID, callback: dict) -> Outgoing: ...


class Bot:
    def __init__(
        self,
        api: BotApi,
        connect: Callable[[], psycopg.Connection],
        clock: Clock,
        chat: channel.Channel,
        holidays: Mapping[date, str],
        settings: Config,
        handlers: Handlers,
    ) -> None:
        self.api = api
        self.clock = clock
        self.chat = chat
        self.holidays = holidays
        self._connect = connect
        self._settings = settings
        self._handlers = handlers
        self._conn = None
        self._handled = deque(maxlen=_REMEMBERED_UPDATES)
        self._failures = {}  # by update id

    def run(self) -> None:
        """Poll until the process ends, backing off while Telegram or the database cannot be used."""
        offset, backoff = 0, _FIRST_BACKOFF_SECONDS
        while True:
            try:
                offset = self.poll_once(offset)
                backoff = _FIRST_BACKOFF_SECONDS
                continue
            except Refused as error:
                if error.code == _TOO_MANY:
                    time.sleep(error.retry_after or DEFAULT_RETRY_AFTER_SECONDS)
                    continue
                log.error("refused by telegram, code=%s", error.code)
            except Unreachable as error:
                log.error("telegram unreachable, code=%s", error.code)
            except psycopg.Error as error:
                # The type only: the message may quote the DSN or a value.
                log.error("database error=%s", type(error).__name__)
                self.close()
            time.sleep(backoff)
            backoff = min(backoff * 2, _MAX_BACKOFF_SECONDS)

    def poll_once(self, offset: int) -> int:
        """Handle what there is from `offset`, and return the offset that confirms what was handled."""
        conn = self._connection()
        params = {"offset": offset, "timeout": self._settings.long_poll_seconds, "allowed_updates": list(_KINDS)}
        timeout = self._settings.long_poll_seconds + _POLL_MARGIN_SECONDS
        for update in self.api.call("getUpdates", params, timeout=timeout):
            update_id = update["update_id"]
            if update_id not in self._handled:
                if not self._handle(conn, update):
                    break
                self._handled.append(update_id)
                self._failures.pop(update_id, None)
            offset = update_id + 1
        return offset

    def close(self) -> None:
        if self._conn:
            self._conn.close()

    def _connection(self) -> psycopg.Connection:
        if self._conn is None or self._conn.closed:
            self._conn = self._connect()
        return self._conn

    def _handle(self, conn: psycopg.Connection, update: dict) -> bool:
        """Whether the update is to be confirmed."""
        kind = next((kind for kind in _KINDS if kind in update), None)
        if kind is None:
            return True
        body = update[kind]
        message = body if kind == "message" else body.get("message")
        if not message or message["chat"]["type"] != "private":
            return True
        user_id = None
        try:
            user_id = accounts.resolve_identity(conn, _CHANNEL, str(body["from"]["id"]))
            if user_id is None:
                return True
            _unblock(conn, user_id)
            self._dispatch(conn, user_id, kind, body)
        except (Refused, Unreachable):
            raise
        except Exception as error:
            # A lost connection is for `run` to open again, and is no fault of the update.
            if conn.closed:
                raise
            update_id = update["update_id"]
            self._failures[update_id] = self._failures.get(update_id, 0) + 1
            if self._failures[update_id] < self._settings.update_tries:
                log.warning("update failed, update_id=%s error=%s", update_id, type(error).__name__)
                return False
            log.error("update given up, update_id=%s error=%s", update_id, type(error).__name__)
            if user_id:
                self._tell_failed(kind, body)
        return True

    def _dispatch(self, conn: psycopg.Connection, user_id: uuid.UUID, kind: str, body: dict) -> None:
        if kind == "message":
            outgoing = self._handlers.message(conn, user_id, body)
        else:
            outgoing = self._handlers.tap(conn, user_id, body)
            self._answer(body["id"], outgoing.toast)
        for call in outgoing.calls:
            self._send(call)

    def _tell_failed(self, kind: str, body: dict) -> None:
        if kind == "message":
            params = {"chat_id": body["chat"]["id"], "text": layout.say("not_saved")}
            self._send(Call("sendMessage", params))
        else:
            self._answer(body["id"], layout.say("tap_failed"))

    def _send(self, call: Call) -> None:
        """A refusal that would come again is logged and dropped: what was saved stays saved."""
        try:
            self.api.call(call.method, call.params, timeout=self._settings.send_timeout_seconds)
        except Refused as error:
            if error.code in (*BAD_TOKEN_CODES, _TOO_MANY):
                raise
            log.warning("reply refused, method=%s code=%s", call.method, error.code)

    def _answer(self, callback_id: str, toast: str | None) -> None:
        params = {"callback_query_id": callback_id}
        if toast:
            params["text"] = toast
        try:
            self.api.call("answerCallbackQuery", params, timeout=self._settings.send_timeout_seconds)
        except (Refused, Unreachable) as error:
            # An old tap can no longer be answered; what it did stands.
            log.info("tap not answered, code=%s", error.code)


def _unblock(conn: psycopg.Connection, user_id: uuid.UUID) -> None:
    query = "UPDATE user_identity SET blocked_at = NULL WHERE user_id = %s AND channel = %s AND blocked_at IS NOT NULL"
    with as_user(conn, user_id):
        conn.execute(query, [user_id, _CHANNEL])
