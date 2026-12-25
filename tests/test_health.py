"""The `vivo` and `telegram` checks (spec-operations.md section 5; B6)."""

from collections.abc import Iterator
from datetime import datetime, timedelta

import psycopg
import pytest

from brain import health
from conftest import connect
from seed import SEEDS
from test_delivery_due import (  # noqa: F401  fixtures
    EVENING,
    MON,
    SUN,
    TUE,
    admin,
    at,
    conn,
    create,
    no_holidays,
    queue,
    user,
)

STALE, STUCK = timedelta(minutes=5), timedelta(minutes=30)
MINUTE = timedelta(minutes=1)


@pytest.fixture
def database(fresh_database: str) -> str:
    """The checks read every user: rows other tests leave would count."""
    return fresh_database


@pytest.fixture
def backup(database: str) -> Iterator[psycopg.Connection]:
    with connect(database, "backup") as conn:
        yield conn


@pytest.fixture
def linked(admin, user):  # noqa: F811
    SEEDS["user_identity"](admin, user)
    return user


def cycles(now: datetime, **changed) -> dict:
    states = {name: {"last_cycle": now.isoformat()} for name in ("bot", "ticker", "sender")}
    return states | changed


class Passes:
    """The passes of one `jobs` process, which remembers what it saw."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn
        self.seen = {}

    def __call__(self, now: datetime, conn="same", states: dict | None = None) -> bool | None:
        conn = self.conn if conn == "same" else conn
        return health.telegram_ok(conn, states or cycles(now), now, STUCK, {}, self.seen)


@pytest.fixture
def passes(backup) -> Passes:
    return Passes(backup)


def row_of(queue, admin, linked, error_code=None, **columns):  # noqa: F811
    row = queue.row(create(queue.conn, linked), **columns)
    if error_code:
        admin.execute("UPDATE outbox SET error_code = %s WHERE id = %s", [error_code, row])
    return row


def test_b6_alive_when_every_process_has_a_recent_cycle():
    assert health.alive(True, cycles(EVENING), EVENING + STALE, STALE)


def test_b6_the_database_down_fails_alive():
    assert not health.alive(False, cycles(EVENING), EVENING, STALE)


@pytest.mark.parametrize("process", ["bot", "ticker", "sender"])
@pytest.mark.parametrize(
    "state",
    [
        {},
        {"last_cycle": (EVENING - STALE - MINUTE).isoformat()},
        {"last_cycle": (EVENING + STALE + MINUTE).isoformat()},
        {"last_cycle": "yesterday"},
    ],
    ids=["no cycle", "stale", "in the future", "not an instant"],
)
def test_b6_one_process_without_a_recent_cycle_fails_alive(process, state):
    assert not health.alive(True, cycles(EVENING, **{process: state}), EVENING, STALE)
    assert health.alive(True, cycles(EVENING), EVENING, STALE)


@pytest.mark.parametrize("process, problem", [("bot", "bad_token"), ("sender", "cannot_send")])
def test_b6_a_refused_token_fails_telegram_with_or_without_a_database(passes, process, problem):
    states = cycles(EVENING, **{process: {"problem": problem}})

    assert passes(EVENING, states=states) is False
    assert passes(EVENING, conn=None, states=states) is False
    assert passes(EVENING) is True
    assert passes(EVENING, conn=None) is None


def test_b6_a_blocked_identity_fails_until_unblocked(passes, admin, queue, linked):  # noqa: F811
    row_of(queue, admin, linked)
    admin.execute("UPDATE user_identity SET blocked_at = %s", [EVENING])

    assert passes(EVENING) is False
    assert passes(EVENING + STUCK + MINUTE) is False
    admin.execute("UPDATE user_identity SET blocked_at = NULL")

    # What waited while blocked is not held against delivery.
    assert passes(EVENING + STUCK + 2 * MINUTE) is True


@pytest.mark.parametrize(
    "columns",
    [{}, {"next_try_at": EVENING + timedelta(hours=1), "error_code": "502", "tries": 1},
     {"next_try_at": EVENING + timedelta(hours=1), "error_code": "429"}],
    ids=["due and not sent", "failing with its retry ahead", "told to wait again and again"],
)  # fmt: skip
def test_b6_a_row_stuck_for_more_than_the_limit_fails_until_sent(columns, passes, admin, queue, linked):  # noqa: F811
    row = row_of(queue, admin, linked, **columns)

    assert passes(EVENING) is True
    assert passes(EVENING + STUCK - MINUTE) is True
    assert passes(EVENING + STUCK + MINUTE) is False
    admin.execute("UPDATE outbox SET status = 'sent', error_code = NULL WHERE id = %s", [row])

    assert passes(EVENING + STUCK + 2 * MINUTE) is True
    assert passes.seen == {}


def test_the_first_pass_counts_nothing_against_an_old_row(passes, admin, queue, linked):  # noqa: F811
    row_of(queue, admin, linked, scheduled_for=at(10, day=SUN))
    row_of(queue, admin, linked, scheduled_for=at(10, day=SUN), error_code="502", next_try_at=at(20))

    assert passes(EVENING) is True


@pytest.mark.parametrize(
    "now, columns",
    [
        (at(23), {"next_try_at": at(9, day=TUE)}),
        (at(23), {"error_code": "502", "next_try_at": at(23, 30)}),
        (at(10, day=TUE), {"next_try_at": at(18, day=TUE), "tries": 1}),
    ],
    ids=["held until waking", "failing while asleep", "held by work after a failure"],
)
def test_what_is_held_is_not_stuck(now, columns, passes, admin, queue, linked):  # noqa: F811
    row_of(queue, admin, linked, **columns)

    assert passes(now) is True
    assert passes(now + STUCK + MINUTE) is True


@pytest.mark.parametrize("status", ["sent", "void", "failed"])
def test_a_row_that_no_longer_waits_is_not_stuck(status, passes, admin, queue, linked):  # noqa: F811
    row = row_of(queue, admin, linked)
    admin.execute("UPDATE outbox SET status = %s WHERE id = %s", [status, row])

    assert passes(EVENING) is True
    assert passes(EVENING + STUCK + MINUTE) is True


@pytest.mark.parametrize(
    "change",
    ["UPDATE app_user SET status = 'disabled'", "DELETE FROM user_identity"],
    ids=["disabled user", "no identity"],
)
def test_the_rows_of_a_user_who_cannot_be_sent_to_do_not_count(change, passes, admin, queue, linked):  # noqa: F811
    row_of(queue, admin, linked)
    admin.execute(change)

    assert passes(EVENING) is True
    assert passes(EVENING + STUCK + MINUTE) is True


def test_time_without_a_database_is_not_counted(passes, admin, queue, linked):  # noqa: F811
    row_of(queue, admin, linked)
    assert passes(EVENING) is True

    assert passes(EVENING + 40 * MINUTE, conn=None) is None

    assert passes(EVENING + 41 * MINUTE) is True


def test_a_lost_connection_empties_what_was_seen(passes, admin, queue, linked):  # noqa: F811
    row_of(queue, admin, linked)
    passes(EVENING)
    passes.conn.close()

    with pytest.raises(psycopg.OperationalError):
        passes(EVENING + MINUTE)

    assert passes.seen == {}


def test_another_error_empties_what_was_seen_and_gives_no_answer(passes, admin, queue, linked, monkeypatch, caplog):  # noqa: F811
    row_of(queue, admin, linked)
    passes(EVENING)

    def broken(*args):
        raise ValueError("Secreto")

    monkeypatch.setattr(health, "load_calendar_in", broken)

    assert passes(EVENING + MINUTE) is None
    assert passes.seen == {}
    assert "ValueError" in caplog.text
    assert "Secreto" not in caplog.text


def test_a_failing_alive_says_which_process(caplog):
    health.alive(True, cycles(EVENING, ticker={}, sender={}), EVENING, STALE)
    assert "vivo fails, no recent cycle: ticker, sender" in caplog.text


def test_a_failing_alive_says_the_database_is_down(caplog):
    health.alive(False, cycles(EVENING), EVENING, STALE)
    assert "vivo fails, the database is down" in caplog.text


def test_a_failing_telegram_says_why(passes, admin, queue, linked, caplog):  # noqa: F811
    row = row_of(queue, admin, linked)
    states = cycles(EVENING, sender={"problem": "cannot_send"})
    passes(EVENING, states=states)
    assert passes(EVENING + STUCK + MINUTE, states=states) is False
    assert f"telegram fails, sender=cannot_send, stuck={row}" in caplog.text


def test_a_blocked_identity_is_named_as_the_reason(passes, admin, linked, caplog):  # noqa: F811
    admin.execute("UPDATE user_identity SET blocked_at = %s WHERE user_id = %s", [EVENING, linked])
    assert passes(EVENING) is False
    assert "telegram fails, blocked" in caplog.text
