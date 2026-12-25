"""The two checks `jobs` reports (spec-operations.md section 5): the processes are alive, and Telegram gets through.

The database is read as `backup`, which bypasses row security: every query says whose rows it reads. Nothing is pinged
or written here. Logs carry process names, problem codes, row ids and error types only.
"""

import logging
import uuid
from collections.abc import Mapping
from datetime import date, datetime, timedelta

import psycopg

from brain import run_state
from brain.calendar_store import load_calendar_in
from brain.db.session import as_user

log = logging.getLogger(__name__)

# The processes that record cycles, and the problem of each that stops Telegram.
PROCESSES = ("bot", "ticker", "sender")
_PROBLEMS = {"bot": run_state.BAD_TOKEN, "sender": run_state.CANNOT_SEND}


def alive(database_up: bool, states: Mapping[str, dict], now: datetime, stale: timedelta) -> bool:
    """The database answers and each process completed a cycle within `stale` of now."""
    if not database_up:
        log.warning("vivo fails, the database is down")
        return False
    silent = [process for process in PROCESSES if not _cycled(states.get(process, {}), now, stale)]
    if silent:
        log.warning("vivo fails, no recent cycle: %s", ", ".join(silent))
    return not silent


def _cycled(state: dict, now: datetime, stale: timedelta) -> bool:
    last = run_state.instant(state.get(run_state.LAST_CYCLE))
    # Far ahead of now: the clock went back, and the age says nothing.
    return last is not None and -stale <= now - last <= stale


def overdue(conn: psycopg.Connection, now: datetime, holidays: Mapping[date, str]) -> set[uuid.UUID]:
    """The pending rows that should have gone by now: due or failing, to a user who is awake and can be sent to."""
    rows = conn.execute(
        "SELECT o.user_id, o.id FROM outbox AS o"
        " JOIN app_user AS u ON u.id = o.user_id AND u.status = 'active'"
        " JOIN user_identity AS i ON i.user_id = o.user_id AND i.channel = 'telegram' AND i.blocked_at IS NULL"
        " WHERE o.status = 'pending' AND (o.next_try_at IS NULL OR o.next_try_at <= %s OR o.error_code IS NOT NULL)",
        [now],
    ).fetchall()
    asleep = {user_id: _is_asleep(conn, user_id, now, holidays) for user_id in {user_id for user_id, _ in rows}}
    return {outbox_id for user_id, outbox_id in rows if not asleep[user_id]}


def _is_asleep(conn: psycopg.Connection, user_id: uuid.UUID, now: datetime, holidays: Mapping[date, str]) -> bool:
    with as_user(conn, user_id):
        return load_calendar_in(conn, user_id, now, holidays).is_asleep(now)


def _any_blocked(conn: psycopg.Connection) -> bool:
    query = (
        "SELECT EXISTS (SELECT FROM user_identity AS i JOIN app_user AS u ON u.id = i.user_id"
        " WHERE u.status = 'active' AND i.channel = 'telegram' AND i.blocked_at IS NOT NULL)"
    )
    return conn.execute(query).fetchone()[0]


def telegram_ok(
    conn: psycopg.Connection | None,
    states: Mapping[str, dict],
    now: datetime,
    stuck: timedelta,
    holidays: Mapping[date, str],
    seen: dict[uuid.UUID, datetime],
) -> bool | None:
    """Whether messages get through; None when the database cannot say and no process reports a problem.

    `seen` is kept by the caller between passes: each overdue row and the first pass that found it so. A pass that cannot
    read the rows empties it, so `stuck` measures only how long delivery was seen to fail. A `psycopg.Error` is the
    caller's.
    """
    problems = [
        f"{process}={code}"
        for process, code in _PROBLEMS.items()
        if states.get(process, {}).get(run_state.PROBLEM) == code
    ]
    rows = None
    try:
        if conn is not None:
            rows, blocked = overdue(conn, now, holidays), _any_blocked(conn)
    except psycopg.Error:
        seen.clear()
        raise
    except Exception as error:
        log.error("the outbox was not read, error=%s", type(error).__name__)
    if rows is None:
        seen.clear()
        return _verdict(problems) if problems else None
    for outbox_id in seen.keys() - rows:
        del seen[outbox_id]
    for outbox_id in rows:
        seen.setdefault(outbox_id, now)
    stuck_ids = sorted(str(outbox_id) for outbox_id, first in seen.items() if now - first > stuck)
    reasons = problems + (["blocked"] if blocked else []) + [f"stuck={outbox_id}" for outbox_id in stuck_ids]
    return _verdict(reasons)


def _verdict(reasons: list[str]) -> bool:
    if reasons:
        log.warning("telegram fails, %s", ", ".join(reasons))
    return not reasons
