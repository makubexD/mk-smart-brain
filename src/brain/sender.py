"""The pass that sends what is queued and edits what is marked, user by user (spec-delivery.md sections 2 to 4).

`ticker` only lists the users; the rest is done as `app`, one user at a time. Logs carry ids and error types only.
"""

import logging
import time as timer
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import psycopg

from brain import channel, config, delivery, run_state
from brain.clock import Clock
from brain.db.session import check_dsn, connect_as

log = logging.getLogger(__name__)

_FILE = "sender.toml"
_TOKEN_VARIABLE = "BRAIN_BOT_TOKEN"  # noqa: S105  the name of an environment variable
_DEFAULT_SECONDS = {
    "poll_seconds": 10,
    "retry_first_seconds": 60,
    "retry_cap_seconds": 1800,
    "send_gap_seconds": 1,
    "send_timeout_seconds": 10,
}


@dataclass(frozen=True)
class Config:
    ticker_dsn: str = field(repr=False)
    app_dsn: str = field(repr=False)
    poll: timedelta
    retry: delivery.Retry
    send_gap: timedelta
    send_timeout: timedelta  # for the channel's own calls
    bot_token: str = field(repr=False)


def load_config() -> Config:
    dsns = config.load(["ticker_dsn", "app_dsn"], _FILE)
    seconds = config.load_numbers(_DEFAULT_SECONDS, _FILE)
    spans = {key: timedelta(seconds=value) for key, value in seconds.items()}
    return Config(
        dsns["ticker_dsn"],
        dsns["app_dsn"],
        spans["poll_seconds"],
        delivery.Retry(spans["retry_first_seconds"], spans["retry_cap_seconds"]),
        spans["send_gap_seconds"],
        spans["send_timeout_seconds"],
        config.load_secret("bot_token", _TOKEN_VARIABLE, _FILE),
    )


def run(
    settings: Config,
    chat: channel.Channel,
    clock: Clock,
    holidays: Mapping[date, str],
    once: bool = False,
    record: run_state.Recorder | None = None,
) -> int:
    """Pass every `settings.poll` until the process ends, connecting again after a database error.

    With `once`, one pass, whose database errors are the caller's: returns how many messages it sent.
    """
    check_dsn(settings.ticker_dsn, "ticker_dsn")
    check_dsn(settings.app_dsn, "app_dsn")
    held = {}
    while True:
        try:
            with (
                connect_as(settings.ticker_dsn, "ticker", "ticker_dsn") as lister,
                connect_as(settings.app_dsn, "app", "app_dsn") as worker,
            ):
                sender = _Sender(worker, chat, clock, holidays, settings, held, record)
                while True:
                    sent = sender.pass_over(lister)
                    if record:
                        record.cycle()
                    if once:
                        return sent
                    timer.sleep(settings.poll.total_seconds())
        except psycopg.Error as error:
            if once:
                raise
            # The type only: the message may quote the DSN or a value.
            log.error("database error=%s", type(error).__name__)
            timer.sleep(settings.poll.total_seconds())


@dataclass
class _Sender:
    conn: psycopg.Connection  # as `app`
    chat: channel.Channel
    clock: Clock
    holidays: Mapping[date, str]
    settings: Config
    held: dict[uuid.UUID, datetime]  # users the channel told to wait, and until when
    record: run_state.Recorder | None
    sent: int = 0

    def pass_over(self, lister: psycopg.Connection) -> int:
        """Every user with a message due or marked, once. Returns how many messages were sent."""
        self.sent = 0
        now = self.clock.now()
        for user_id in _users_with_work(lister, now):
            if user_id in self.held and now < self.held[user_id]:
                continue
            self.held.pop(user_id, None)
            try:
                if not self._serve(user_id):
                    break
            except Exception as error:
                # A lost connection is for the caller to open again; anything else is this user's alone.
                if self.conn.broken:
                    raise
                log.error("sending failed, user_id=%s error=%s", user_id, type(error).__name__)
        return self.sent

    def _serve(self, user_id: uuid.UUID) -> bool:
        """The user's messages, then edits. False when the channel cannot send to anyone."""
        stopped = self._send_messages(user_id)
        # A failure that may pass ends the messages only; the edits are still tried.
        if not stopped or isinstance(stopped.answer, channel.Transient):
            stopped = self._edit_messages(user_id)
        if not stopped:
            return True
        if stopped.retry_at:
            self.held[user_id] = stopped.retry_at
        return not isinstance(stopped.answer, channel.Misconfigured)

    def _send_messages(self, user_id: uuid.UUID) -> delivery.Outcome | None:
        """Send until nothing is left (None), or until an answer that stops."""
        args = (self.conn, user_id, self.clock, self.chat, self.holidays)
        while True:
            outcome = self._spaced(delivery.send_next(*args, self.settings.retry))
            if _stops(outcome):
                return outcome
            for outbox_ids in outcome.rejected_lines:
                single = self._spaced(delivery.send_single(*args, outbox_ids, self.settings.retry))
                if _stops(single):
                    return single
            if not outcome.answer:
                return None

    def _edit_messages(self, user_id: uuid.UUID) -> delivery.Outcome | None:
        """Edit until nothing is marked (None), or until an answer that stops."""
        while True:
            outcome = delivery.edit_next(self.conn, user_id, self.clock, self.chat)
            if outcome.answer:
                self._note(outcome.answer)
                timer.sleep(self.settings.send_gap.total_seconds())
            if _stops(outcome):
                return outcome
            if not outcome.answer:
                return None

    def _spaced(self, outcome: delivery.Outcome) -> delivery.Outcome:
        """Count a message sent, and leave the gap after any call to the channel."""
        if outcome.answer:
            self._note(outcome.answer)
            self.sent += isinstance(outcome.answer, channel.Sent)
            timer.sleep(self.settings.send_gap.total_seconds())
        return outcome

    def _note(self, answer: channel.Answer) -> None:
        """Record whether the token is refused. A failure that may pass says nothing about it."""
        if not self.record:
            return
        match answer:
            case channel.Misconfigured():
                self.record.problem(run_state.CANNOT_SEND)
            case channel.Sent() | channel.Rejected() | channel.Blocked() | channel.Wait():
                self.record.solved()


def _stops(outcome: delivery.Outcome) -> bool:
    """An answer after which nothing more goes to the user for now."""
    return outcome.answer is not None and not isinstance(outcome.answer, channel.Sent | channel.Rejected)


def _users_with_work(conn: psycopg.Connection, now: datetime) -> list[uuid.UUID]:
    """Read as `ticker`, which bypasses row security and reads no title or name."""
    rows = conn.execute(
        "SELECT DISTINCT o.user_id FROM outbox AS o JOIN app_user AS u ON u.id = o.user_id"
        " WHERE u.status = 'active' AND (o.stale_at IS NOT NULL"
        " OR (o.status = 'pending' AND (o.next_try_at IS NULL OR o.next_try_at <= %s))) ORDER BY o.user_id",
        [now],
    ).fetchall()
    return [user_id for (user_id,) in rows]
