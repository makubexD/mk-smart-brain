"""The update loop: who sent an update, which handler it goes to, and when it is confirmed.

It holds no rules. A handler writes through its module, commits, and returns what to send. Logs carry ids, codes and
error types only.
"""

import logging
import re
import time
import uuid
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Protocol

import psycopg

from brain import (
    accounts,
    answers,
    backup_notices,
    backup_taps,
    callbacks,
    capture,
    channel,
    config,
    delivery,
    holiday_notice,
    item_taps,
    layout,
    lost_updates,
    prompts,
    replies,
    run_state,
    screen_text,
    screens,
    settings_taps,
    signin_chat,
    swipes,
    trip_taps,
    view_taps,
    week_taps,
)  # fmt: skip
from brain.bot_api import BAD_TOKEN_CODES, DEFAULT_RETRY_AFTER_SECONDS, BotApi, Refused, Unreachable
from brain.clock import Clock
from brain.db.session import as_user
from brain.outgoing import Call, Outgoing, say

log = logging.getLogger(__name__)

_FILE = "bot.toml"
_TOKEN_VARIABLE = "BRAIN_BOT_TOKEN"  # noqa: S105  the name of an environment variable
_LOST_AFTER_HOURS = 24
_WAITING_POLL_SECONDS, _BACKUP_WAIT_MINUTES = 5, 30
_BACKUP_REMOTE = "drive"
# What `rclone` takes as a remote's name, without what would need quoting.
_REMOTE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]*")  # `rclone` reads a leading - as a flag
_DEFAULT_NUMBERS = {
    "long_poll_seconds": 30,
    "update_tries": 3,
    "send_timeout_seconds": 10,
    "lost_after_hours": _LOST_AFTER_HOURS,
    "waiting_poll_seconds": _WAITING_POLL_SECONDS,
    "backup_wait_minutes": _BACKUP_WAIT_MINUTES,
}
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
    app_dsn: str = field(default="", repr=False)
    bot_token: str = field(default="", repr=False)
    lost_after_hours: float = _LOST_AFTER_HOURS
    waiting_poll_seconds: float = _WAITING_POLL_SECONDS
    backup_wait_minutes: float = _BACKUP_WAIT_MINUTES
    # The OAuth client of «Cambiar cuenta»; empty when not configured.
    google_client_id: str = field(default="", repr=False)
    google_client_secret: str = field(default="", repr=False)
    backup_remote: str = _BACKUP_REMOTE

    @property
    def backup_wait(self) -> timedelta:
        return timedelta(minutes=self.backup_wait_minutes)


def load_config() -> Config:
    app_dsn = config.load(["app_dsn"], _FILE)["app_dsn"]
    numbers = config.load_numbers(_DEFAULT_NUMBERS, _FILE)
    if not isinstance(numbers["update_tries"], int):
        raise config.ConfigError(f"update_tries is not a whole number in {_FILE}")
    texts = config.load_optional(["google_client_id", "google_client_secret", "backup_remote"], _FILE)
    texts["backup_remote"] = texts["backup_remote"] or _BACKUP_REMOTE
    if not _REMOTE_NAME.fullmatch(texts["backup_remote"]):
        raise config.ConfigError(f"backup_remote may hold letters, digits, _ and - only in {_FILE}")
    token = config.load_secret("bot_token", _TOKEN_VARIABLE, _FILE)
    return Config(**numbers, **texts, app_dsn=app_dsn, bot_token=token)


class _SavedNotShown(Exception):
    """An item was saved and its reply could not be written."""


class Handlers(Protocol):
    def message(self, conn: psycopg.Connection, user_id: uuid.UUID, message: dict) -> Outgoing: ...

    def tap(self, conn: psycopg.Connection, user_id: uuid.UUID, callback: dict) -> Outgoing: ...


class ChatHandlers:
    """What a message and a tap get back."""

    def __init__(
        self,
        clock: Clock,
        holidays: Mapping[date, str],
        record: run_state.Recorder | None = None,
        backup_wait: timedelta = timedelta(minutes=_BACKUP_WAIT_MINUTES),
        sign_in: signin_chat.SignIn | None = None,
    ) -> None:
        self._clock = clock
        self._holidays = holidays
        self._record = record
        self._backup_wait = backup_wait
        self._sign_in = sign_in

    def message(self, conn: psycopg.Connection, user_id: uuid.UUID, message: dict) -> Outgoing:
        chat_id = message["chat"]["id"]
        text = message.get("text")
        if text is not None:
            if text.startswith("/"):
                name = text.split()[0].removeprefix("/").partition("@")[0]
                return screens.command(conn, user_id, self._clock.now(), name, chat_id, self._holidays)
            if "reply_to_message" in message:
                # None: a reply to anything that is not a question, which is captured.
                if answered := answers.reply(conn, user_id, self._clock.now(), message):
                    return answered
                if acted := swipes.reply(conn, user_id, self._clock.now(), message):
                    return acted
            # After the answers, so that «Hoy» replied to a date question still means today.
            if name := screen_text.bottom_command(text):
                return screens.command(conn, user_id, self._clock.now(), name, chat_id, self._holidays)
            return Outgoing((self._capture(conn, user_id, message, text),))
        calls = [say(chat_id, layout.say("no_files"))]
        if caption := message.get("caption"):
            calls.append(self._capture(conn, user_id, message, caption))
        return Outgoing(tuple(calls))

    def tap(self, conn: psycopg.Connection, user_id: uuid.UUID, callback: dict) -> Outgoing:
        code, parts = callbacks.unpack(callback.get("data", ""))
        if code in screens.CODES:
            return screens.tap(conn, user_id, self._clock.now(), code, parts, callback["message"])
        if code == callbacks.SETTINGS:
            return settings_taps.tap(conn, user_id, self._clock.now(), parts, callback["message"])
        if code == callbacks.API_KEYS:
            return settings_taps.keys_tap(conn, user_id, self._clock.now(), parts, callback["message"])
        if code == callbacks.BACKUP and self._record:
            now = self._clock.now()
            message = callback["message"]
            wait, sign_in = self._backup_wait, self._sign_in
            return backup_taps.tap(conn, user_id, now, self._record, parts, message, wait, sign_in)
        if code == callbacks.WEEK:
            return week_taps.tap(conn, user_id, self._clock.now(), self._holidays, parts, callback["message"])
        if code == callbacks.TRIP:
            return trip_taps.tap(conn, user_id, self._clock.now(), parts, callback["message"])
        if code == callbacks.VIEW_ACT:
            return view_taps.tap(conn, user_id, self._clock.now(), parts, callback["message"])
        if code in item_taps.CODES:
            return self._item_tap(conn, user_id, callback["message"], code, parts)
        if code == callbacks.NEW_HELD:
            return answers.ask_held()
        if code == callbacks.PICK_HELD:
            return answers.pick_held(conn, user_id, self._clock.now(), callback["message"], parts)
        if code == callbacks.ASK_PART:
            return answers.ask_part(conn, user_id, parts)
        if code == callbacks.PICK_ITEM:
            return swipes.pick(conn, user_id, self._clock.now(), callback["message"], parts)
        part_codes = (callbacks.REMOVE_PART, callbacks.CHOOSE_PART, callbacks.REDRAW_REPLY, callbacks.PART_ABOVE)
        if code not in part_codes:
            return Outgoing(toast=layout.say("gone"))
        tapped = replies.tap(conn, user_id, self._clock.now(), code, parts)
        message = callback["message"]
        chat_id = message["chat"]["id"]
        calls = []
        if tapped.edit:
            text, keyboard = tapped.edit
            params = {"chat_id": chat_id, "message_id": message["message_id"], "text": text}
            calls.append(Call("editMessageText", params | {"reply_markup": {"inline_keyboard": keyboard}}))
        if tapped.notice:
            calls.append(say(chat_id, *tapped.notice))
        return Outgoing(tuple(calls), tapped.toast)

    def _item_tap(
        self, conn: psycopg.Connection, user_id: uuid.UUID, message: dict, code: str, parts: list[str]
    ) -> Outgoing:
        message_id = message["message_id"]
        # Telegram leaves the buttons out of a message it no longer gives.
        shown = message.get("reply_markup", {}).get("inline_keyboard")
        sent_at = datetime.fromtimestamp(message["date"], UTC) if message.get("date") else None
        done = item_taps.tap(conn, user_id, self._clock.now(), code, parts, str(message_id), shown, sent_at)
        chat_id = message["chat"]["id"]
        calls = []
        if done.keyboard is not None:
            params = {"chat_id": chat_id, "message_id": message_id}
            calls.append(Call("editMessageReplyMarkup", params | {"reply_markup": {"inline_keyboard": done.keyboard}}))
        calls += [say(chat_id, *each) for each in (*done.follow_ups, *done.notices)]
        return Outgoing(tuple(calls), done.toast, done.redraw is not None, done.asks)

    def _capture(self, conn: psycopg.Connection, user_id: uuid.UUID, message: dict, text: str) -> Call:
        """Save it, then render the reply: a failure to render keeps what was saved."""
        chat_id = message["chat"]["id"]
        result = capture.capture(
            conn,
            user_id,
            self._clock.now(),
            text,
            _CHANNEL,
            f"{chat_id}:{message['message_id']}",
            said_at=datetime.fromtimestamp(message["date"], UTC),
        )
        try:
            with as_user(conn, user_id):
                said, keyboard = replies.reply(conn, user_id, result)
        except Exception as error:
            # What was saved is never reported as not saved. A proposal or a question saved no item.
            if conn.closed or not isinstance(result, capture.Captured):
                raise
            raise _SavedNotShown from error
        return say(chat_id, said, keyboard)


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
        record: run_state.Recorder | None = None,
        sign_in: signin_chat.SignIn | None = None,
    ) -> None:
        self.api = api
        self.clock = clock
        self.chat = chat
        self.holidays = holidays
        self.record = record
        self.sign_in = sign_in
        self._connect = connect
        self._settings = settings
        self._handlers = handlers
        self._conn = None
        self._handled = deque(maxlen=_REMEMBERED_UPDATES)
        self._failures = {}  # by update id
        self._offset = 0  # confirms what was handled
        self._handled_count = 0

    def run(self, once: bool = False) -> int:
        """Poll until the process is stopped, then confirm what was handled; return how many updates that was.

        With `once`, one poll, whose errors are the caller's.
        """
        try:
            if once:
                self.poll_once(self._offset)
            else:
                self._set_menu()
                self._poll_until_stopped()
        except KeyboardInterrupt:
            log.info("stopping")
        self._confirm()
        return self._handled_count

    def _set_menu(self) -> None:
        """The commands Telegram offers. The bot works without them, so a failure does not stop it."""
        try:
            params = {"commands": screen_text.command_menu()}
            self.api.call("setMyCommands", params, timeout=self._settings.send_timeout_seconds)
        except (Refused, Unreachable) as error:
            if isinstance(error, Refused):
                self._note_refusal(error)
            log.warning("command menu not set, code=%s", error.code)

    def _poll_until_stopped(self) -> None:
        """Back off while Telegram or the database cannot be used."""
        backoff = _FIRST_BACKOFF_SECONDS
        while True:
            try:
                self.poll_once(self._offset)
                backoff = _FIRST_BACKOFF_SECONDS
                continue
            except Refused as error:
                self._note_refusal(error)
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

    def _note_refusal(self, refused: Refused) -> None:
        if self.record and refused.code in BAD_TOKEN_CODES:
            self.record.problem(run_state.BAD_TOKEN)

    def _confirm(self) -> None:
        """Without a last `getUpdates`, the last update handled is delivered again."""
        if not self._offset:
            return
        try:
            params = {"offset": self._offset, "timeout": 0}
            self.api.call("getUpdates", params, timeout=self._settings.send_timeout_seconds)
        except (Refused, Unreachable) as error:
            log.warning("updates not confirmed, code=%s", error.code)

    def poll_once(self, offset: int) -> int:
        """Handle what there is from `offset`, and return the offset that confirms what was handled."""
        conn = self._connection()
        seconds = self._poll_seconds()
        params = {"offset": offset, "timeout": seconds, "allowed_updates": list(_KINDS)}
        timeout = seconds + _POLL_MARGIN_SECONDS
        polled = self.api.call("getUpdates", params, timeout=timeout)
        if self.record:
            self.record.solved()
            longest = timedelta(hours=self._settings.lost_after_hours)
            lost_updates.note_gap(self.record, self.clock.now(), longest)
            self.record.cycle()
        for update in polled:
            update_id = update["update_id"]
            if update_id not in self._handled:
                if not self._handle(conn, update):
                    break
                self._handled.append(update_id)
                self._failures.pop(update_id, None)
                self._handled_count += 1
            offset = self._offset = update_id + 1
        if self.record:
            timeout = self._settings.send_timeout_seconds
            lost_updates.send_notice(self.record, conn, self.api, self.clock.now(), self.holidays, timeout)
            backup_notices.send(self.record, conn, self.api, self.clock.now(), self.holidays, timeout)
            holiday_notice.send(self.record, conn, self.api, self.clock.now(), self.holidays, timeout)
            # After the notices: the result of an earlier copy goes before a new one is asked for.
            if self.sign_in:
                self.sign_in.step(conn, self.api, self.clock.now(), self.holidays, timeout)
        return offset

    def _poll_seconds(self) -> float:
        """Short while a sign-in or the result of a requested copy is expected, so that it is told soon."""
        if self.sign_in and self.sign_in.waiting:
            return self._settings.waiting_poll_seconds
        if self.record and backup_notices.waiting(self.record, self.clock.now(), self._settings.backup_wait):
            return self._settings.waiting_poll_seconds
        return self._settings.long_poll_seconds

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
        except Refused, Unreachable:
            raise
        except Exception as error:
            # A lost connection is for `run` to open again, and is no fault of the update.
            if conn.closed:
                raise
            cause = type(error.__cause__ if isinstance(error, _SavedNotShown) else error).__name__
            update_id = update["update_id"]
            self._failures[update_id] = self._failures.get(update_id, 0) + 1
            if self._failures[update_id] < self._settings.update_tries:
                log.warning("update failed, update_id=%s error=%s", update_id, cause)
                return False
            log.error("update given up, update_id=%s error=%s", update_id, cause)
            if user_id:
                self._tell_failed(kind, body, saved=isinstance(error, _SavedNotShown))
        return True

    def _dispatch(self, conn: psycopg.Connection, user_id: uuid.UUID, kind: str, body: dict) -> None:
        if kind == "message":
            outgoing = self._handlers.message(conn, user_id, body)
        else:
            outgoing = self._handlers.tap(conn, user_id, body)
            self._answer(body["id"], outgoing.toast)
        for call in outgoing.calls:
            self._send(call)
        if outgoing.asks:
            chat_id = (body if kind == "message" else body["message"])["chat"]["id"]
            for question in outgoing.asks:
                self._ask(conn, user_id, chat_id, question)
        if outgoing.redraw:
            self._redraw(conn, user_id)

    def _redraw(self, conn: psycopg.Connection, user_id: uuid.UUID) -> None:
        """Edit what a tap marked. What was written stands, and the sender edits what is left marked."""
        try:
            while True:
                answer = delivery.edit_next(conn, user_id, self.clock, self.chat).answer
                if not isinstance(answer, channel.Sent | channel.Rejected):
                    return
        except Exception as error:
            # Never a failed update: the tap would be handled again and say it was already done.
            log.warning("edit after a tap failed, error=%s", type(error).__name__)

    def _tell_failed(self, kind: str, body: dict, saved: bool) -> None:
        if kind == "message":
            params = {"chat_id": body["chat"]["id"], "text": layout.say("saved" if saved else "not_saved")}
            self._send(Call("sendMessage", params))
        else:
            self._answer(body["id"], layout.say("tap_failed"))

    def _ask(self, conn: psycopg.Connection, user_id: uuid.UUID, chat_id: int, question: prompts.Question) -> None:
        """Send a question and keep it under the id it was sent as, so that a reply to it is known."""
        params = {"chat_id": chat_id, "text": prompts.hinted(question.text), "reply_markup": {"force_reply": True}}
        sent = self._send(Call("sendMessage", params))
        if sent is None:
            return
        with as_user(conn, user_id):
            prompts.add_in(
                conn,
                user_id,
                self.clock.now(),
                str(sent["message_id"]),
                question.kind,
                item_id=question.item_id,
                part_id=question.part_id,
                sent_message_id=question.sent_message_id,
                outbox_id=question.outbox_id,
                seen=question.seen,
                subject=question.subject,
                trip_id=question.trip_id,
            )

    def _send(self, call: Call) -> dict | bool | None:
        """What Telegram returned. A refusal that would come again is logged and dropped, and returns None: what was
        saved stays saved.
        """
        try:
            return self.api.call(call.method, call.params, timeout=self._settings.send_timeout_seconds)
        except Refused as error:
            if error.code in (*BAD_TOKEN_CODES, _TOO_MANY):
                raise
            log.warning("reply refused, method=%s code=%s", call.method, error.code)
            return None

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
