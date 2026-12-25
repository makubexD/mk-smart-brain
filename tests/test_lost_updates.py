"""The notice that updates may have been lost (spec-operations.md section 5; B8)."""

from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import psycopg
import pytest

from brain import layout, lost_updates, run_state
from brain.bot_api import BotApi
from brain.clock import FixedClock
from conftest import connect
from test_bot_updates import fake, handlers, make, refusal, sender_id, sent_texts  # noqa: F401  fixtures
from test_delivery_due import EVENING, MON, TUE, admin, at, conn, user  # noqa: F401  fixtures

RESEND = "Si escribiste algo en ese tiempo, puede que no lo tenga: envíalo otra vez."
NOTICE = f"Estuve sin conexión del dom 1 mar al lun 2 mar.\n{RESEND}"
OFF = timedelta(hours=30)
# The preset week sleeps from 22 to 9.
ASLEEP, AWAKE_AGAIN = at(23, day=MON), at(10, day=TUE)


@pytest.fixture
def database(fresh_database: str) -> str:
    """One owner at most: no other test's users."""
    return fresh_database


@pytest.fixture
def owner(admin, user, sender_id):  # noqa: F811
    admin.execute("UPDATE app_user SET is_owner = true WHERE id = %s", [user])
    return sender_id


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(EVENING)


@pytest.fixture
def start(make, clock: FixedClock, tmp_path: Path) -> Callable:  # noqa: F811
    """A bot as its process starts: what it remembers is what the state file holds."""

    def start():
        loop = make()
        loop.clock = clock
        loop.record = run_state.Recorder(tmp_path, "bot", clock)
        return loop

    return start


def poll(loop, clock: FixedClock, now: datetime) -> None:
    clock.set(now)
    loop.poll_once(0)


def last_polled(start: Callable, clock: FixedClock, when: datetime):
    """A bot that answered at `when` and has not polled since."""
    loop = start()
    poll(loop, clock, when)
    return loop


def test_b8_after_a_long_gap_the_owner_is_told_once(owner, fake, start, clock):  # noqa: F811
    loop = last_polled(start, clock, EVENING - OFF)

    poll(loop, clock, EVENING)
    poll(loop, clock, EVENING + timedelta(minutes=1))

    assert sent_texts(fake) == [NOTICE]
    assert [params["chat_id"] for method, params in fake.calls if method == "sendMessage"] == [str(owner)]


def test_a_short_gap_says_nothing(owner, fake, start, clock):  # noqa: F811
    loop = last_polled(start, clock, EVENING - timedelta(hours=2))

    poll(loop, clock, EVENING)

    assert sent_texts(fake) == []


def test_a_first_start_says_nothing(owner, fake, start, clock):  # noqa: F811
    poll(start(), clock, EVENING)

    assert sent_texts(fake) == []


def test_a_sleeping_owner_is_told_after_waking(owner, fake, start, clock):  # noqa: F811
    loop = last_polled(start, clock, ASLEEP - OFF)

    poll(loop, clock, ASLEEP)
    assert sent_texts(fake) == []
    poll(loop, clock, AWAKE_AGAIN)

    assert sent_texts(fake) == [NOTICE]


def test_a_restart_before_the_notice_keeps_it(owner, fake, start, clock):  # noqa: F811
    poll(last_polled(start, clock, ASLEEP - OFF), clock, ASLEEP)

    poll(start(), clock, AWAKE_AGAIN)

    assert sent_texts(fake) == [NOTICE]


def test_two_gaps_before_waking_make_one_notice(owner, fake, start, clock):  # noqa: F811
    # Both ends of the second gap are at night: Monday 23 and Wednesday 5.
    second = ASLEEP + OFF
    loop = last_polled(start, clock, ASLEEP - OFF)
    poll(loop, clock, ASLEEP)

    poll(loop, clock, second)
    poll(loop, clock, at(10, day=second.date()))

    assert sent_texts(fake) == [f"Estuve sin conexión del dom 1 mar al mié 4 mar.\n{RESEND}"]


@pytest.mark.parametrize(
    "failure",
    [httpx.ConnectError("invented"), refusal(401), refusal(403), refusal(404), refusal(429)],
    ids=["unreachable", "401", "403", "404", "429"],
)
def test_a_notice_that_did_not_go_is_sent_on_the_next_poll(failure, owner, fake, start, clock):  # noqa: F811
    loop = last_polled(start, clock, EVENING - OFF)
    fake.replies = [httpx.Response(200, json={"ok": True, "result": []}), failure]

    poll(loop, clock, EVENING)
    poll(loop, clock, EVENING + timedelta(minutes=1))
    poll(loop, clock, EVENING + timedelta(minutes=2))

    assert sent_texts(fake) == [NOTICE] * 2


def test_a_limit_is_waited_out(owner, fake, start, clock):  # noqa: F811
    loop = last_polled(start, clock, EVENING - OFF)
    limit = refusal(429, parameters={"retry_after": 300})
    fake.replies = [httpx.Response(200, json={"ok": True, "result": []}), limit]

    poll(loop, clock, EVENING)
    poll(loop, clock, EVENING + timedelta(minutes=4))
    assert sent_texts(fake) == [NOTICE]
    poll(loop, clock, EVENING + timedelta(minutes=5))

    assert sent_texts(fake) == [NOTICE] * 2


def test_with_no_linked_chat_it_waits(owner, fake, start, clock, admin):  # noqa: F811
    loop = last_polled(start, clock, EVENING - OFF)
    admin.execute("DELETE FROM user_identity")

    poll(loop, clock, EVENING)

    assert sent_texts(fake) == []
    assert loop.record.get("lost_since") is not None


def test_a_closed_connection_is_the_loops(owner, fake, clock, tmp_path, database):  # noqa: F811
    record = run_state.Recorder(tmp_path, "bot", clock)
    record.update(lost_since=EVENING - OFF, lost_until=EVENING)
    closed = connect(database, "app")
    closed.close()

    with fake.client() as client, pytest.raises(psycopg.OperationalError):
        lost_updates.send_notice(record, closed, BotApi("invented", client), EVENING, {}, 10)

    assert record.get("lost_since") is not None


def test_another_refusal_drops_it(owner, fake, start, clock, caplog):  # noqa: F811
    loop = last_polled(start, clock, EVENING - OFF)
    fake.replies = [httpx.Response(200, json={"ok": True, "result": []}), refusal(400)]

    poll(loop, clock, EVENING)
    poll(loop, clock, EVENING + timedelta(minutes=1))

    assert sent_texts(fake) == [NOTICE]
    assert "400" in caplog.text


def test_an_error_in_the_notice_keeps_it_and_the_poll_goes_on(owner, fake, start, clock, monkeypatch, caplog):  # noqa: F811
    loop = last_polled(start, clock, EVENING - OFF)

    def broken(day, this_year):
        raise ValueError("Secreto")

    with monkeypatch.context() as patch:
        patch.setattr(layout, "day_text", broken)
        poll(loop, clock, EVENING)
    assert sent_texts(fake) == []
    assert "Secreto" not in caplog.text
    poll(loop, clock, EVENING + timedelta(minutes=1))

    assert sent_texts(fake) == [NOTICE]


def test_with_no_owner_it_waits(fake, start, clock, admin, user, sender_id):  # noqa: F811
    loop = last_polled(start, clock, EVENING - OFF)
    poll(loop, clock, EVENING)
    assert sent_texts(fake) == []

    admin.execute("UPDATE app_user SET is_owner = true WHERE id = %s", [user])
    poll(loop, clock, EVENING + timedelta(minutes=1))

    assert sent_texts(fake) == [NOTICE]
