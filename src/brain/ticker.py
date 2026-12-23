"""One pass over the due follow-up rows (spec-follow-up.md section 7).

Connected as `ticker`, which bypasses row security: every query filters by the user. It reads no title or name, and
takes no lock on an item. Logs carry ids and error types only.
"""

import logging
import uuid
from collections.abc import Mapping
from datetime import date, datetime

import psycopg

from brain import follow_up_store, pacing, schedule
from brain.calendar_store import load_calendar_in
from brain.clock import Clock
from brain.db.session import as_user

log = logging.getLogger(__name__)

# The most rows of one user in one pass; the rest stay due for the next.
BATCH_SIZE = 100


def tick(conn: psycopg.Connection, clock: Clock, holidays: Mapping[date, str]) -> int:
    """Queue a message for every row that is due, and move its next instant. Returns how many were queued."""
    now = clock.now()
    # No lock: the rows are claimed, and read again, in each user's own transaction.
    users = conn.execute(
        "SELECT DISTINCT f.user_id FROM follow_up AS f JOIN app_user AS u ON u.id = f.user_id"
        " WHERE u.status = 'active' AND f.next_fire_at <= %s ORDER BY f.user_id",
        [now],
    ).fetchall()
    queued = 0
    for (user_id,) in users:
        try:
            queued += _tick_user(conn, user_id, now, holidays)
        except Exception as error:
            # A lost connection is for the caller to open again; anything else is this user's alone.
            if conn.broken:
                raise
            log.error("the pass failed, user_id=%s error=%s", user_id, type(error).__name__)
    return queued


def _tick_user(conn: psycopg.Connection, user_id: uuid.UUID, now: datetime, holidays: Mapping[date, str]) -> int:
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
