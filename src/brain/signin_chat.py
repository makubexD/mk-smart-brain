"""«Cambiar cuenta»: the sign-in to Google from the chat (spec-operations.md section 3).

`bot` holds one pending sign-in, in memory only, and takes it one step further after each poll of Telegram. Only the
owner can start it. Logs carry codes and error types only.
"""

import dataclasses
import logging
import uuid
from collections.abc import Mapping
from datetime import date, datetime, timedelta

import httpx
import psycopg

from brain import account_link, accounts, backup_notices, backup_text, google_signin, lost_updates, run_state
from brain.bot_api import BotApi
from brain.clock import FixedClock
from brain.db.session import as_user
from brain.telegram_channel import chat_id_of

log = logging.getLogger(__name__)

# The wait Telegram asked for before the outcome is sent again.
_NOT_BEFORE = "signin_not_before"


class SignIn:
    def __init__(
        self,
        client: httpx.Client,
        client_id: str,
        client_secret: str,
        remote: str,
        timeout: float,
        record: run_state.Recorder,
    ) -> None:
        self._client = client
        self._client_id = client_id
        self._client_secret = client_secret
        self._remote = remote
        self._timeout = timeout
        self._record = record
        self._pending: google_signin.Pending | None = None  # a code the owner has not typed yet
        self._next_at: datetime | None = None  # when Google is asked again
        # The token and the address, kept until they are written.
        self._granted: tuple[google_signin.Token, str | None] | None = None
        self._outcome: str | None = None  # what the owner has not heard yet
        self._owner: tuple[uuid.UUID, str | None] | None = None  # who started it, and from which account

    @property
    def waiting(self) -> bool:
        return self._pending is not None or self._granted is not None

    def start(self, conn: psycopg.Connection, now: datetime) -> str:
        """Ask Google for a code, in place of any sign-in going on. Returns what the owner hears."""
        if not self._client_id or not self._client_secret:
            return backup_text.say("no_client")
        if account_link.other_remote(self._record.directory, self._remote):
            log.warning("sign-in not started: rclone.conf is not only the remote of backup_remote")
            return backup_text.say("other_remote")
        # Read before Google is asked: a change during the call takes this sign-in back too.
        owner = _owner(conn)
        try:
            pending = google_signin.start(self._client, self._client_id, now, self._timeout)
        except google_signin.BadClient:
            log.warning("sign-in not started: google refused the client")
            return backup_text.say("bad_client")
        except google_signin.Unreachable:
            log.warning("sign-in not started: google unreachable")
            return backup_text.say("no_google")
        self._end(None)
        self._owner = owner
        self._pending = pending
        self._next_at = now + timedelta(seconds=pending.interval)
        return backup_text.say("sign_in", url=pending.url, code=pending.user_code)

    def step(
        self,
        conn: psycopg.Connection,
        api: BotApi,
        now: datetime,
        holidays: Mapping[date, str],
        send_timeout: float,
    ) -> None:
        """Ask Google when it is time, write a granted account, and say how it ended. Nothing here stops the bot."""
        try:
            self._drop_if_owner_changed(conn)
            self._ask_google(now)
            # Asked again: Google was called in between.
            self._drop_if_owner_changed(conn)
            self._write(now)
        except Exception as error:
            if conn.closed:
                raise
            # The type only: the message may hold a path or a value.
            log.error("sign-in failed, error=%s", type(error).__name__)
            self._end(backup_text.say("unlinked"))
        outcome = self._outcome
        if outcome is not None and lost_updates.tell_owner(
            self._record, conn, api, now, holidays, send_timeout, _NOT_BEFORE, "sign-in", lambda _: outcome
        ):
            self._outcome = None
            self._record.update(**{_NOT_BEFORE: None})

    def _drop_if_owner_changed(self, conn: psycopg.Connection) -> None:
        """`relink` and `disable` take the sign-in back: it is not finished for who started it before them."""
        if self.waiting and _owner(conn) != self._owner:
            log.warning("sign-in dropped: the owner changed")
            self._end(backup_text.say("unlinked"))

    def _ask_google(self, now: datetime) -> None:
        pending = self._pending
        if pending is None:
            return
        if now >= pending.expires_at:
            self._end(backup_text.say("unlinked"))
            return
        # A wait longer than the interval is a clock gone back.
        if timedelta(0) < self._next_at - now <= timedelta(seconds=pending.interval):
            return
        self._next_at = now + timedelta(seconds=pending.interval)
        try:
            answer = google_signin.poll(self._client, self._client_id, self._client_secret, pending, now, self._timeout)
        except google_signin.Unreachable:
            log.warning("sign-in: google unreachable")
            return
        match answer:
            case google_signin.Slower(interval):
                self._pending = dataclasses.replace(pending, interval=interval)
                self._next_at = now + timedelta(seconds=interval)
            case google_signin.Refused(code):
                log.warning("sign-in refused, code=%s", code)
                self._end(backup_text.say("no_drive" if code == "scope" else "unlinked"))
            case google_signin.Token():
                address = google_signin.email(self._client, answer.access, self._timeout)
                self._pending, self._granted = None, (answer, address)

    def _write(self, now: datetime) -> None:
        # A new request would replace the asked one before its result is sent.
        if self._granted is None or backup_notices.untold(self._record):
            return
        token, address = self._granted
        try:
            request = account_link.write(
                self._record.directory,
                self._remote,
                self._client_id,
                self._client_secret,
                token,
                address,
                FixedClock(now),
            )
        except account_link.OtherRemote:
            log.warning("account not written: rclone.conf is not only the remote of backup_remote")
            self._end(backup_text.say("other_remote"))
            return
        if request is None:  # a copy is running: tried again at the next poll
            return
        backup_notices.ask(self._record, request, now)
        said = backup_text.say("linked") if address is None else backup_text.say("linked_email", email=address)
        self._end(said)

    def _end(self, outcome: str | None) -> None:
        self._pending = self._granted = None
        self._outcome = outcome


def _owner(conn: psycopg.Connection) -> tuple[uuid.UUID, str | None] | None:
    owner = accounts.owner_id(conn)
    if owner is None:
        return None
    with as_user(conn, owner):
        return owner, chat_id_of(conn, owner)
