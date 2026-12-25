"""What `ticker` and `sender` leave in their state files after a pass (spec-operations.md section 5)."""

import uuid
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest

from brain import __main__ as cli
from brain import run_state, sender, ticker
from brain.channel import Blocked, Misconfigured, Rejected, Transient, Wait
from brain.clock import FixedClock
from conftest import USER_A
from fake_bot_api import FakeBotApi
from seed import SEEDS
from test_delivery_due import EVENING, admin, conn, create, no_holidays, queue, user  # noqa: F401
from test_delivery_send import channel  # noqa: F401
from test_sender import TOKEN, config_directory, dsn, row_of, settings, slept, write_settings  # noqa: F401
from test_ticker_process import seed_due, ticker_dsn, write

NOW = datetime(2026, 12, 19, 10, 30, tzinfo=UTC)


@pytest.fixture
def database(fresh_database: str) -> str:
    return fresh_database


@pytest.fixture
def state(tmp_path: Path) -> Path:
    directory = tmp_path / "recorded"
    directory.mkdir(mode=0o700)
    return directory


def cycle_of(directory: Path, process: str) -> datetime | None:
    return run_state.instant(run_state.read(directory, process).get("last_cycle"))


def run_command(command: str, config_directory: Path, database: str, monkeypatch: pytest.MonkeyPatch) -> int:
    write_settings(config_directory, ticker_dsn=dsn(database, "ticker"), app_dsn=dsn(database, "app"), bot_token=TOKEN)
    write(config_directory, ticker_dsn(database))
    client = FakeBotApi().client()
    monkeypatch.setattr(cli.httpx, "Client", lambda: client)
    monkeypatch.setattr(cli, "SystemClock", lambda: FixedClock(NOW))
    monkeypatch.setattr(cli.logging, "basicConfig", lambda **kwargs: None)
    return cli.main([command, "--once"])


@pytest.mark.parametrize("command", ["ticker", "sender"])
def test_a_pass_of_the_command_records_its_cycle(command, config_directory, database, state, monkeypatch):
    monkeypatch.setenv("BRAIN_STATE_DIR", str(state))

    assert run_command(command, config_directory, database, monkeypatch) == 0

    assert cycle_of(state, command) == NOW


@pytest.mark.parametrize("command", ["ticker", "sender"])
def test_a_command_without_the_state_directory_says_so(command, config_directory, database, monkeypatch, capsys):
    monkeypatch.delenv("BRAIN_STATE_DIR")

    assert run_command(command, config_directory, database, monkeypatch) == 1

    assert "BRAIN_STATE_DIR" in capsys.readouterr().err


def fail(*args, **kwargs):
    raise psycopg.OperationalError("Secreto")


def test_a_ticker_pass_stopped_by_the_database_records_nothing(database, state, monkeypatch):
    monkeypatch.setattr(ticker, "_pass", fail)
    record = run_state.Recorder(state, "ticker", FixedClock(NOW))

    with pytest.raises(psycopg.OperationalError):
        ticker.run(ticker_dsn(database), FixedClock(NOW), {}, once=True, record=record)

    assert cycle_of(state, "ticker") is None


def test_a_sender_pass_stopped_by_the_database_records_nothing(settings, channel, state, monkeypatch):
    monkeypatch.setattr(sender, "_users_with_work", fail)
    record = run_state.Recorder(state, "sender", FixedClock(NOW))

    with pytest.raises(psycopg.OperationalError):
        sender.run(settings, channel, FixedClock(NOW), {}, once=True, record=record)

    assert cycle_of(state, "sender") is None


@pytest.mark.parametrize("step", ["_tick_user", "_fire"], ids=["a user's step", "an item"])
def test_a_ticker_pass_with_a_failure_records_nothing(step, database, state, monkeypatch):
    with psycopg.connect(database) as superuser:
        SEEDS["app_user"](superuser, USER_A)
    seed_due(database, 1, (USER_A,))

    def broken(*args, **kwargs):
        raise RuntimeError("Secreto")

    monkeypatch.setattr(ticker, step, broken)
    now = datetime.now(UTC)
    record = run_state.Recorder(state, "ticker", FixedClock(now))

    assert ticker.run(ticker_dsn(database), FixedClock(now), {}, once=True, record=record) == 0

    assert cycle_of(state, "ticker") is None


def test_a_refused_token_stays_until_telegram_accepts_it(queue, settings, channel, slept, state, monkeypatch):
    record = run_state.Recorder(state, "sender", FixedClock(EVENING))

    def one_pass():
        sender.run(settings, channel, FixedClock(EVENING), {}, once=True, record=record)
        return run_state.read(state, "sender").get("problem")

    row_of(queue)
    channel.answers = [Misconfigured("401")]
    assert one_pass() == "cannot_send"
    assert cycle_of(state, "sender") == EVENING

    with monkeypatch.context() as patch:
        patch.setattr(sender, "_users_with_work", lambda conn, now: [])
        assert one_pass() == "cannot_send"

    channel.answers = [Transient("502")]
    assert one_pass() == "cannot_send"

    row_of(queue)
    assert one_pass() is None


@pytest.mark.parametrize("answer", [Rejected("400"), Blocked(), Wait(60)], ids=["rejected", "blocked", "wait"])
def test_an_answer_that_shows_the_token_was_accepted_clears_it(answer, queue, settings, channel, slept, state):
    record = run_state.Recorder(state, "sender", FixedClock(EVENING))
    record.problem("cannot_send")
    row_of(queue)
    channel.answers = [answer]

    sender.run(settings, channel, FixedClock(EVENING), {}, once=True, record=record)

    assert record.get("problem") is None
