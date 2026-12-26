import json
import logging
from datetime import UTC, datetime, timedelta

import pytest

from brain import run_state
from brain.clock import FixedClock
from brain.config import ConfigError

NOW = datetime(2026, 12, 19, 10, 30, tzinfo=UTC)


@pytest.fixture
def clock():
    return FixedClock(NOW)


@pytest.fixture
def state(tmp_path):
    directory = tmp_path / "state"
    directory.mkdir(mode=0o700)
    yield directory
    directory.chmod(0o700)


def test_a_cycle_is_read_back(state, clock):
    run_state.Recorder(state, "bot", clock).cycle()
    values = run_state.read(state, "bot")
    assert run_state.instant(values["last_cycle"]) == NOW
    assert [path.name for path in state.iterdir()] == ["bot.json"]


def test_a_restart_keeps_the_cycle_and_drops_the_problem(state, clock):
    first = run_state.Recorder(state, "bot", clock)
    first.cycle()
    first.problem("bad_token")
    assert run_state.read(state, "bot")["problem"] == "bad_token"
    clock.advance(timedelta(hours=1))
    second = run_state.Recorder(state, "bot", clock)
    assert second.get("problem") is None
    assert run_state.instant(second.get("last_cycle")) == NOW
    assert "problem" not in run_state.read(state, "bot")


def test_solved_drops_the_problem(state, clock):
    record = run_state.Recorder(state, "sender", clock)
    record.problem("cannot_send")
    record.solved()
    assert record.get("problem") is None
    assert "problem" not in run_state.read(state, "sender")


def test_update_keeps_values_and_writes_instants_with_their_zone(state, clock):
    record = run_state.Recorder(state, "bot", clock)
    record.update(lost_since=NOW, count=2)
    assert record.get("lost_since") == "2026-12-19T10:30:00+00:00"
    assert run_state.read(state, "bot") == {"lost_since": "2026-12-19T10:30:00+00:00", "count": 2}


def test_an_instant_without_a_zone_is_refused(state, clock):
    with pytest.raises(ValueError):
        run_state.Recorder(state, "bot", clock).update(lost_since=NOW.replace(tzinfo=None))


@pytest.mark.parametrize("text", [None, 3, "", "yesterday", "2026-12-19T10:30:00"])
def test_what_is_not_an_instant_reads_as_none(text):
    assert run_state.instant(text) is None


@pytest.mark.parametrize(
    "content, reason",
    [(b"{Secreto", "JSONDecodeError"), (b"[1]", "not an object"), (b"\xff\xfe", "UnicodeDecodeError")],
)
def test_a_corrupt_file_reads_as_empty_and_the_next_cycle_overwrites_it(state, clock, caplog, content, reason):
    (state / "bot.json").write_bytes(content)
    assert run_state.read(state, "bot") == {}
    assert f"state file of bot not read: {reason}" in caplog.text
    assert "Secreto" not in caplog.text
    run_state.Recorder(state, "bot", clock).cycle()
    assert json.loads((state / "bot.json").read_text()) == {"last_cycle": NOW.isoformat()}


def test_a_missing_file_reads_as_empty(state):
    assert run_state.read(state, "bot") == {}


def test_a_write_that_fails_is_logged_and_the_value_stands(state, clock, caplog):
    record = run_state.Recorder(state, "bot", clock)
    state.chmod(0o500)
    with caplog.at_level(logging.WARNING):
        record.cycle()
    assert run_state.instant(record.get("last_cycle")) == NOW
    assert "PermissionError" in caplog.text
    assert str(state) not in caplog.text


def test_the_directory_comes_from_the_variable(state, monkeypatch):
    monkeypatch.setenv("BRAIN_STATE_DIR", str(state))
    assert run_state.directory() == state


@pytest.mark.parametrize("case", ["unset", "file", "read_only", "open_to_others", "in_a_repository"])
def test_a_directory_that_cannot_be_used_is_named_by_its_variable_only(state, monkeypatch, case):
    if case == "unset":
        monkeypatch.delenv("BRAIN_STATE_DIR", raising=False)
    elif case == "file":
        (state / "plain").write_text("")
        monkeypatch.setenv("BRAIN_STATE_DIR", str(state / "plain"))
    elif case == "open_to_others":
        state.chmod(0o770)
        monkeypatch.setenv("BRAIN_STATE_DIR", str(state))
    elif case == "in_a_repository":
        (state.parent / ".git").mkdir()
        monkeypatch.setenv("BRAIN_STATE_DIR", str(state))
    else:
        state.chmod(0o500)
        monkeypatch.setenv("BRAIN_STATE_DIR", str(state))
    with pytest.raises(ConfigError) as error:
        run_state.directory()
    assert "BRAIN_STATE_DIR" in str(error.value)
    assert str(state) not in str(error.value)


def test_a_file_that_cannot_be_read_is_logged_by_type_only(state, caplog):
    (state / "bot.json").mkdir()
    assert run_state.read(state, "bot") == {}
    assert "IsADirectoryError" in caplog.text
    assert str(state) not in caplog.text


def test_an_interrupted_write_leaves_no_temporary_file(state, clock, monkeypatch):
    def interrupted(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(run_state.json, "dump", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run_state.Recorder(state, "bot", clock).cycle()
    assert list(state.iterdir()) == []
