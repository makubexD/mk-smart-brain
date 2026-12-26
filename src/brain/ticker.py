"""One pass over the due follow-up rows and the morning checks (spec-follow-up.md sections 6 and 7).

Connected as `ticker`, which bypasses row security: every query filters by the user. It reads no title or name, and
takes no lock on an item. Logs carry ids and error types only.
"""

import logging
import math
import time as timer
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import partial

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from brain import config, follow_up_store, pacing, run_state, schedule, settings
from brain.calendar_store import load_calendar_in
from brain.clock import Clock
from brain.db.session import as_user, check_dsn, connect_as

log = logging.getLogger(__name__)

# The pause between two passes, and before connecting again after a database error.
PASS_INTERVAL = timedelta(seconds=30)
# The only role the pass runs as: any other would be refused rows, or be allowed more than a pass may do.
ROLE = "ticker"
# The most rows of one user in one pass; the rest stay due for the next.
BATCH_SIZE = 100
# How long after the end of sleep the morning check may still go.
MORNING_WINDOW = timedelta(hours=3)
# When it goes for a week with no sleep block.
NO_SLEEP_WAKE = time(9)
# No «yesterday» of any zone starts earlier than this before now.
YESTERDAY_REACH = timedelta(days=3)
_FILE = "ticker.toml"
# So that a database that hangs cannot hang the pass.
_DEFAULT_NUMBERS = {"connect_timeout_seconds": 10, "statement_timeout_seconds": 30, "lock_timeout_seconds": 10}


@dataclass
class _Tally:
    queued: int = 0
    failed: int = 0  # users' steps and items


def load_dsn() -> str:
    """`ticker_dsn` of `ticker.toml`, with the timeouts."""
    dsn = config.load(["ticker_dsn"], _FILE)["ticker_dsn"]
    check_dsn(dsn, "ticker_dsn")
    numbers = config.load_numbers(_DEFAULT_NUMBERS, _FILE)
    statement_ms, lock_ms = (int(numbers[key] * 1000) for key in ("statement_timeout_seconds", "lock_timeout_seconds"))
    # A keyword replaces the DSN's own, so its options are carried over.
    configured = conninfo_to_dict(dsn).get("options", "")
    return make_conninfo(
        dsn,
        connect_timeout=math.ceil(numbers["connect_timeout_seconds"]),
        options=f"{configured} -c statement_timeout={statement_ms} -c lock_timeout={lock_ms}".strip(),
    )


def run(
    dsn: str,
    clock: Clock,
    holidays: Mapping[date, str],
    once: bool = False,
    record: run_state.Recorder | None = None,
) -> int:
    """Pass every `PASS_INTERVAL` until the process ends, connecting again after a database error.

    With `once`, one pass, whose errors are the caller's: returns how many messages it queued.
    """
    check_dsn(dsn, "ticker_dsn")
    while True:
        try:
            with connect_as(dsn, ROLE, "ticker_dsn") as conn:
                while True:
                    tally = _pass(conn, clock, holidays)
                    # A failure means that someone's reminders have stopped.
                    if record and not tally.failed:
                        record.cycle()
                    if once:
                        return tally.queued
                    timer.sleep(PASS_INTERVAL.total_seconds())
        except psycopg.Error as error:
            if once:
                raise
            # The type only: the message may quote the DSN or a value.
            log.error("database error=%s", type(error).__name__)
            timer.sleep(PASS_INTERVAL.total_seconds())


def tick(conn: psycopg.Connection, clock: Clock, holidays: Mapping[date, str]) -> int:
    """Queue a message for every row that is due, and move its next instant, then the morning checks.

    Returns how many messages were queued.
    """
    return _pass(conn, clock, holidays).queued


def _pass(conn: psycopg.Connection, clock: Clock, holidays: Mapping[date, str]) -> _Tally:
    tally = _Tally()
    now = clock.now()
    # No lock: the rows are claimed, and read again, in each user's own transaction.
    due = conn.execute(
        "SELECT DISTINCT f.user_id FROM follow_up AS f JOIN app_user AS u ON u.id = f.user_id"
        " WHERE u.status = 'active' AND f.next_fire_at <= %s ORDER BY f.user_id",
        [now],
    ).fetchall()
    _each_user(conn, due, partial(_tick_user, tally=tally), now, holidays, tally)
    # Due rows or not: what was delivered yesterday is what counts.
    reminded = conn.execute(
        "SELECT DISTINCT o.user_id FROM outbox AS o JOIN app_user AS u ON u.id = o.user_id"
        " WHERE u.status = 'active' AND o.kind IN ('reminder', 'ask') AND o.delivered_at >= %s ORDER BY o.user_id",
        [now - YESTERDAY_REACH],
    ).fetchall()
    _each_user(conn, reminded, _check_morning, now, holidays, tally)
    return tally


def _each_user(
    conn: psycopg.Connection,
    users: list[tuple[uuid.UUID]],
    step: Callable[[psycopg.Connection, uuid.UUID, datetime, Mapping[date, str]], int],
    now: datetime,
    holidays: Mapping[date, str],
    tally: _Tally,
) -> None:
    for (user_id,) in users:
        try:
            tally.queued += step(conn, user_id, now, holidays)
        except Exception as error:
            # A lost connection is for the caller to open again; anything else is this user's alone.
            if conn.broken:
                raise
            tally.failed += 1
            log.error("the pass failed, user_id=%s error=%s", user_id, type(error).__name__)


def _check_morning(conn: psycopg.Connection, user_id: uuid.UUID, now: datetime, holidays: Mapping[date, str]) -> int:
    """Queue today's morning check if it may go now and something is open from yesterday. 1 if it was queued."""
    with as_user(conn, user_id):
        if not settings.registry.value(conn, user_id, "morning_check"):
            return 0
        calendar = load_calendar_in(conn, user_id, now, holidays)
        wake = _wake_of_window(calendar, now)
        if not wake:
            return 0
        today = wake.astimezone(calendar.zone).date()
        if not follow_up_store.yesterday_open_in(conn, user_id, today - timedelta(days=1), calendar.zone):
            return 0
        # One a day: another pass, or a restarted ticker, finds the row and queues nothing.
        check = conn.execute(
            "INSERT INTO daily_check (id, user_id, day) VALUES (%s, %s, %s)"
            " ON CONFLICT (user_id, day) DO NOTHING RETURNING id",
            [uuid.uuid4(), user_id, today],
        ).fetchone()
        if not check:
            return 0
        conn.execute(
            "INSERT INTO outbox (id, user_id, daily_check_id, kind, scheduled_for) VALUES (%s, %s, %s, 'check', %s)",
            [uuid.uuid4(), user_id, check[0], wake],
        )
    return 1


def _wake_of_window(calendar: schedule.Calendar, now: datetime) -> datetime | None:
    """The end of sleep, if `now` is within the morning window that it opens."""
    if any(block.kind == "sleep" for block in calendar.blocks):
        wake = calendar.next_wake(now - MORNING_WINDOW)
    else:
        today = now.astimezone(calendar.zone).date()
        wake = datetime.combine(today, NO_SLEEP_WAKE, calendar.zone).astimezone(UTC)
    return wake if wake and now - MORNING_WINDOW < wake <= now else None


def _tick_user(
    conn: psycopg.Connection, user_id: uuid.UUID, now: datetime, holidays: Mapping[date, str], tally: _Tally
) -> int:
    queued = 0
    with as_user(conn, user_id):
        rows = conn.execute(
            "SELECT id, item_id, next_fire_at FROM follow_up WHERE user_id = %s AND next_fire_at <= %s"
            " ORDER BY item_id LIMIT %s FOR UPDATE SKIP LOCKED",
            [user_id, now, BATCH_SIZE],
        ).fetchall()
        if not rows:
            return 0
        calendar = load_calendar_in(conn, user_id, now, holidays)
        rules = follow_up_store.rules_in(conn, user_id)
        for follow_up_id, item_id, _ in rows:
            try:
                # A savepoint of its own: one item that fails leaves the others in the transaction.
                with conn.transaction():
                    queued += _fire(conn, user_id, follow_up_id, item_id, calendar, rules, now)
            except Exception as error:
                if conn.broken:
                    raise
                tally.failed += 1
                log.error("the item failed, user_id=%s item_id=%s error=%s", user_id, item_id, type(error).__name__)
    return queued


def _fire(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    follow_up_id: uuid.UUID,
    item_id: uuid.UUID,
    calendar: schedule.Calendar,
    rules: pacing.Settings,
    now: datetime,
) -> int:
    """Decide again from the facts of now. 1 if a message was queued, 0 if the row only moved."""
    facts = follow_up_store.facts_in(conn, user_id, item_id)
    fire = pacing.next_fire(facts, calendar, rules, now)
    if not fire or fire.at > now:
        follow_up_store.set_next_fire(conn, user_id, item_id, fire.at if fire else None)
        return 0
    skipped = pacing.skipped(facts, calendar, rules, fire.at, now)
    attempt = conn.execute(
        "INSERT INTO follow_up_attempt (id, user_id, follow_up_id, scheduled_for, kind, fired_at, skipped)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (user_id, follow_up_id, scheduled_for) DO NOTHING"
        " RETURNING id",
        [uuid.uuid4(), user_id, follow_up_id, fire.at, fire.kind, now, skipped],
    ).fetchone()
    if attempt:
        conn.execute(
            "INSERT INTO outbox (id, user_id, attempt_id, item_id, kind, scheduled_for, skipped)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [uuid.uuid4(), user_id, attempt[0], item_id, fire.kind, fire.at, skipped],
        )
    following = pacing.next_after(facts, calendar, rules, now, fire.at, fire.kind)
    follow_up_store.set_next_fire(conn, user_id, item_id, following)
    return 1 if attempt else 0
