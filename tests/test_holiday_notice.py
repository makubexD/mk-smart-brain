"""Telling the owner that a year has no national holidays listed."""

from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from brain import accounts, holiday_notice, run_state
from brain.clock import FixedClock
from test_bot_updates import fake, handlers, make, refusal, sender_id, sent_texts  # noqa: F401  fixtures
from test_delivery_due import EVENING, MON, TUE, admin, at, conn, user  # noqa: F401  fixtures
from test_lost_updates import owner, poll  # noqa: F401  fixtures

TAIL = ": esos días los trato como normales. Agrégalos en PE.csv y actualiza la app."
NEXT_YEAR = f"No tengo los feriados de 2027{TAIL}"
NO_POLL_DATA = httpx.Response(200, json={"ok": True, "result": []})
# The preset week sleeps from 22 to 9.
ASLEEP, AWAKE_AGAIN = at(23, day=MON), at(10, day=TUE)


@pytest.fixture
def database(fresh_database: str) -> str:
    """One owner at most: no other test's users."""
    return fresh_database


def listed(*years: int) -> dict[date, str]:
    return {date(year, 1, 1): "invented" for year in years}


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(EVENING)


@pytest.fixture
def start(make, clock: FixedClock, tmp_path: Path) -> Callable:
    """A bot as its process starts: what it remembers is what the state file holds."""

    def start(*years: int):
        loop = make()
        loop.clock = clock
        loop.holidays = listed(*(years or (2026,)))
        loop.record = run_state.Recorder(tmp_path, "bot", clock)
        return loop

    return start


def test_a_missing_year_is_told_once(owner, fake, start, clock, monkeypatch):
    loop = start()
    poll(loop, clock, EVENING)
    assert sent_texts(fake) == [NEXT_YEAR]

    monkeypatch.setattr(accounts, "owner_id", lambda conn: pytest.fail("nothing to tell, yet the database is asked"))
    poll(loop, clock, EVENING + timedelta(minutes=1))
    poll(start(), clock, EVENING + timedelta(minutes=2))

    assert sent_texts(fake) == [NEXT_YEAR]


def test_two_missing_years_are_named_together(owner, fake, start, clock):
    poll(start(2020), clock, EVENING)

    assert sent_texts(fake) == [f"No tengo los feriados de 2026 y 2027{TAIL}"]


def test_a_sleeping_owner_is_told_after_waking(owner, fake, start, clock):
    loop = start()

    poll(loop, clock, ASLEEP)
    assert sent_texts(fake) == []
    poll(loop, clock, AWAKE_AGAIN)

    assert sent_texts(fake) == [NEXT_YEAR]


def test_a_failed_send_is_sent_on_the_next_poll(owner, fake, start, clock):
    loop = start()
    fake.replies = [NO_POLL_DATA, httpx.ConnectError("invented")]

    poll(loop, clock, EVENING)
    poll(loop, clock, EVENING + timedelta(minutes=1))

    assert sent_texts(fake) == [NEXT_YEAR] * 2
    assert loop.record.get("holidays_told") == [2027]


def test_a_limit_is_waited_out(owner, fake, start, clock):
    loop = start()
    fake.replies = [NO_POLL_DATA, refusal(429, parameters={"retry_after": 300})]

    poll(loop, clock, EVENING)
    poll(loop, clock, EVENING + timedelta(minutes=4))
    assert sent_texts(fake) == [NEXT_YEAR]
    poll(loop, clock, EVENING + timedelta(minutes=5))

    assert sent_texts(fake) == [NEXT_YEAR] * 2
    assert loop.record.get("holidays_not_before") is None


def test_a_further_year_is_one_more_message(owner, fake, start, clock):
    loop = start()
    poll(loop, clock, EVENING)
    # So that the year jumped over is not also told as a time without polls.
    loop.record.update(**{run_state.LAST_CYCLE: None})

    poll(loop, clock, datetime(2027, 3, 1, 19, tzinfo=EVENING.tzinfo))

    assert sent_texts(fake) == [NEXT_YEAR, f"No tengo los feriados de 2027 y 2028{TAIL}"]


def test_a_year_added_says_nothing_about_those_already_told(owner, fake, start, clock):
    loop = start(2028)
    loop.record.update(holidays_told=[2028, 2029])

    poll(loop, clock, datetime(2028, 3, 1, 19, tzinfo=EVENING.tzinfo))

    assert sent_texts(fake) == []


@pytest.mark.parametrize("told", ["2027", [None], 2027])
def test_a_malformed_record_counts_as_nothing_told(told, owner, fake, start, clock):
    loop = start()
    loop.record.update(holidays_told=told)

    poll(loop, clock, EVENING)

    assert sent_texts(fake) == [NEXT_YEAR]


def test_with_no_year_missing_nothing_is_said_or_written(owner, fake, start, clock):
    loop = start(2026, 2027)

    poll(loop, clock, EVENING)

    assert sent_texts(fake) == []
    assert loop.record.get("holidays_told") is None


def test_with_no_owner_nothing_is_said(sender_id, fake, start, clock):
    poll(start(), clock, EVENING)

    assert sent_texts(fake) == []


def test_an_error_in_the_text_is_logged_and_the_poll_goes_on(owner, fake, start, clock, monkeypatch, caplog):
    def broken(years):
        raise RuntimeError("secret words")

    monkeypatch.setattr(holiday_notice, "_text", broken)
    loop = start()

    poll(loop, clock, EVENING)

    assert sent_texts(fake) == []
    assert "RuntimeError" in caplog.text and "secret words" not in caplog.text
    assert loop.record.get("holidays_told") is None


# Already the next year in UTC, still this one for the owner.
NEW_YEARS_EVE = datetime(2026, 12, 31, 20, tzinfo=EVENING.tzinfo)


def test_the_year_is_the_owners_not_the_one_of_utc(owner, fake, start, clock, caplog):
    loop = start(2026, 2027)

    poll(loop, clock, NEW_YEARS_EVE)
    assert sent_texts(fake) == []
    assert loop.record.get("holidays_told") is None
    assert "missing holidays" not in caplog.text
    loop.record.update(**{run_state.LAST_CYCLE: None})
    poll(loop, clock, NEW_YEARS_EVE + timedelta(hours=14))

    assert sent_texts(fake) == [f"No tengo los feriados de 2028{TAIL}"]
