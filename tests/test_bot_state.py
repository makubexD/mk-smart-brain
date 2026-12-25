"""What `bot` leaves in its state file after a poll (spec-operations.md section 5)."""

from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from brain import run_state
from brain.bot_api import Unreachable
from brain.clock import FixedClock
from test_bot_updates import (  # noqa: F401  fixtures
    MENU_SET,
    fake,
    handlers,
    make,
    refusal,
    run_until_stopped,
    updates,
)
from test_delivery_due import EVENING

LATER = EVENING + timedelta(hours=1)


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(EVENING)


@pytest.fixture
def record(tmp_path: Path, clock: FixedClock) -> run_state.Recorder:
    return run_state.Recorder(tmp_path, "bot", clock)


@pytest.fixture
def loop(make, record):  # noqa: F811
    loop = make()
    loop.record = record
    return loop


def state(record: run_state.Recorder) -> tuple:
    return run_state.instant(record.get("last_cycle")), record.get("problem")


def test_a_poll_records_its_cycle(loop, record, tmp_path):
    loop.poll_once(0)

    assert run_state.instant(run_state.read(tmp_path, "bot")["last_cycle"]) == EVENING


def test_an_unreachable_poll_leaves_the_earlier_cycle(fake, loop, record, clock):  # noqa: F811
    loop.poll_once(0)
    clock.set(LATER)
    fake.replies = [httpx.ConnectError("invented")]

    with pytest.raises(Unreachable):
        loop.poll_once(0)

    assert state(record) == (EVENING, None)


@pytest.mark.parametrize("code", [401, 404])
def test_a_refused_token_is_recorded_until_a_good_poll(fake, loop, record, clock, monkeypatch, code):  # noqa: F811
    loop.poll_once(0)
    clock.set(LATER)
    # The menu, then the poll.
    fake.replies = [MENU_SET, refusal(code)]

    run_until_stopped(loop, monkeypatch, 1)

    assert state(record) == (EVENING, "bad_token")
    loop.poll_once(0)
    assert state(record) == (LATER, None)


def test_a_token_refused_at_the_menu_is_recorded(fake, loop, record, monkeypatch):  # noqa: F811
    fake.replies = [refusal(401), httpx.ConnectError("invented")]

    run_until_stopped(loop, monkeypatch, 1)

    assert state(record) == (None, "bad_token")


def test_another_refusal_is_no_problem_with_the_token(fake, loop, record, monkeypatch):  # noqa: F811
    fake.replies = [MENU_SET, refusal(409)]

    run_until_stopped(loop, monkeypatch, 1)

    assert state(record) == (None, None)
