"""`python -m brain ticker` as a process: two at once, killed, and with a wrong configuration (spec N15).

The process uses the real clock, so the users here have no week blocks. A test holds the ticker at a point with a lock
of its own, and kills it there.
"""

import logging
import os
import random
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from brain import availability, follow_up_store, items, ticker
from brain.clock import SystemClock
from conftest import PASSWORDS, USER_A, USER_B, connect
from seed import SEEDS

APPLICATION = "ticker-under-test"
DEADLINE_SECONDS = 20
PROCESS_SECONDS = 120


@pytest.fixture(autouse=True)
def no_holidays(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(follow_up_store, "_holidays", dict)


@pytest.fixture
def database(fresh_database: str) -> str:
    with psycopg.connect(fresh_database) as admin:
        SEEDS["app_user"](admin, USER_A)
        SEEDS["app_user"](admin, USER_B)
    return fresh_database


def seed_due(database: str, count: int, users: tuple[uuid.UUID, ...] = (USER_A, USER_B)) -> None:
    """`count` items of each user with a clock time of an hour ago, so each fires on the next pass."""
    created = datetime.now(UTC) - timedelta(hours=2)
    due = items.At(created + timedelta(hours=1))
    with connect(database, "app") as conn:
        for user_id in users:
            for _ in range(count):
                item_id = items.create(conn, user_id, created, "x", dates={"on": due}).item_id
                availability.set_moment(conn, user_id, created, item_id, "any")


def ticker_dsn(database: str, role: str = "ticker") -> str:
    return make_conninfo(database, user=role, password=PASSWORDS[role], application_name=APPLICATION)


@pytest.fixture
def configuration(database: str, tmp_path: Path) -> Path:
    directory = tmp_path / "config"
    directory.mkdir(mode=0o700)
    write(directory, ticker_dsn(database))
    (tmp_path / "state").mkdir(mode=0o700)
    return directory


def write(directory: Path, dsn: str) -> None:
    path = directory / "ticker.toml"
    path.write_text(f'ticker_dsn = "{dsn}"\n', encoding="utf-8")
    path.chmod(0o600)


def start(configuration: Path, *arguments: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-m", "brain", "ticker", *arguments],
        env={
            **os.environ,
            "BRAIN_CONFIG_DIR": str(configuration),
            "BRAIN_STATE_DIR": str(configuration.parent / "state"),
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def finish(process: subprocess.Popen) -> tuple[int, str, str]:
    out, errors = process.communicate(timeout=PROCESS_SECONDS)
    return process.returncode, out.strip(), errors.strip()


def once(configuration: Path) -> str:
    code, out, errors = finish(start(configuration, "--once"))
    assert code == 0, errors
    return out


@pytest.fixture
def started() -> Iterator[list[subprocess.Popen]]:
    """The processes a test leaves running: none outlives it."""
    processes: list[subprocess.Popen] = []
    yield processes
    for process in processes:
        process.kill()
        process.communicate(timeout=PROCESS_SECONDS)


def scalar(database: str, query: str) -> int:
    with psycopg.connect(database, autocommit=True) as admin:
        return admin.execute(query).fetchone()[0]


def wait_until(condition: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + DEADLINE_SECONDS
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.01)


def backends(database: str, extra: str = "true") -> int:
    query = f"SELECT count(*) FROM pg_stat_activity WHERE application_name = '{APPLICATION}' AND {extra}"
    return scalar(database, query)


def wait_blocked(database: str, statement: str) -> None:
    held = f"wait_event_type = 'Lock' AND query LIKE '{statement}%'"
    wait_until(lambda: backends(database, held) == 1, f"the ticker to wait at {statement}")


def kill(process: subprocess.Popen) -> None:
    process.kill()
    process.communicate(timeout=PROCESS_SECONDS)


def queued(database: str) -> tuple[int, int]:
    """(attempts, outbox rows)"""
    attempts = scalar(database, "SELECT count(*) FROM follow_up_attempt")
    return attempts, scalar(database, "SELECT count(*) FROM outbox")


def assert_each_fired_once(database: str, count: int) -> None:
    assert queued(database) == (count, count)
    assert scalar(database, "SELECT count(DISTINCT follow_up_id) FROM follow_up_attempt") == count
    assert scalar(database, "SELECT count(*) FROM follow_up WHERE next_fire_at <= now()") == 0


def test_one_pass_then_nothing_new(database: str, configuration: Path) -> None:
    seed_due(database, 50)

    assert [once(configuration), once(configuration)] == ["queued: 100", "queued: 0"]

    assert_each_fired_once(database, 100)


def test_n15_two_tickers_fire_each_row_once(
    database: str, configuration: Path, started: list[subprocess.Popen]
) -> None:
    seed_due(database, 50)
    with psycopg.connect(database) as holder:
        holder.execute("SELECT 1 FROM app_user WHERE id = %s FOR UPDATE", [USER_A])
        slow = start(configuration, "--once")
        started.append(slow)
        wait_blocked(database, "INSERT INTO follow_up_attempt")

        # It skips the rows the slow one holds, without waiting for them.
        assert once(configuration) == "queued: 50"
        assert slow.poll() is None

    code, out, errors = finish(slow)
    assert (code, out) == (0, "queued: 50"), errors
    assert_each_fired_once(database, 100)


def test_n15_a_kill_before_the_commit(database: str, configuration: Path, started: list[subprocess.Popen]) -> None:
    seed_due(database, 50)
    with psycopg.connect(database) as holder:
        # The ticker still reads the table.
        holder.execute("LOCK TABLE outbox IN EXCLUSIVE MODE")
        process = start(configuration)
        started.append(process)
        wait_blocked(database, "INSERT INTO outbox")
        kill(process)

    wait_until(lambda: backends(database) == 0, "the killed ticker's session to end")
    assert queued(database) == (0, 0)

    assert once(configuration) == "queued: 100"
    assert_each_fired_once(database, 100)


def test_n15_a_kill_after_the_first_commit(database: str, configuration: Path, started: list[subprocess.Popen]) -> None:
    seed_due(database, 50)
    with psycopg.connect(database) as holder:
        # The second user's attempts wait for their key to the user.
        holder.execute("SELECT 1 FROM app_user WHERE id = %s FOR UPDATE", [USER_B])
        process = start(configuration)
        started.append(process)
        wait_blocked(database, "INSERT INTO follow_up_attempt")
        kill(process)

    wait_until(lambda: backends(database) == 0, "the killed ticker's session to end")
    assert queued(database) == (50, 50)

    assert once(configuration) == "queued: 50"
    assert_each_fired_once(database, 100)


def test_kills_at_random_points_leave_whole_batches(
    database: str, configuration: Path, started: list[subprocess.Popen]
) -> None:
    seed_due(database, 50)

    for _ in range(10):
        process = start(configuration)
        started.append(process)
        wait_until(lambda: backends(database) or queued(database)[0] == 100, "the ticker to connect")
        time.sleep(random.uniform(0, 0.1))
        kill(process)
        wait_until(lambda: backends(database) == 0, "the killed ticker's session to end")
        attempts, rows = queued(database)
        assert attempts == rows
        # One transaction a user: all of a user's rows or none.
        assert attempts % 50 == 0

    once(configuration)
    assert_each_fired_once(database, 100)


class Stop(Exception):
    """Ends the loop of a test."""


def test_the_loop_connects_again_after_a_database_error(
    database: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    pauses = []

    def pause(seconds: float) -> None:
        pauses.append(seconds)
        if len(pauses) == 1:
            # After the first pass: its connection is lost, and there is something new to queue.
            seed_due(database, 1, (USER_A,))
            with psycopg.connect(database, autocommit=True) as admin:
                admin.execute(
                    "SELECT pg_terminate_backend(pid, 5000) FROM pg_stat_activity WHERE application_name = %s",
                    [APPLICATION],
                )
        if len(pauses) == 3:
            raise Stop

    monkeypatch.setattr(ticker.timer, "sleep", pause)
    caplog.set_level(logging.DEBUG)

    with pytest.raises(Stop):
        ticker.run(ticker_dsn(database), SystemClock(), {})

    assert queued(database) == (1, 1)
    assert pauses == [ticker.PASS_INTERVAL.total_seconds()] * 3
    assert "database error=" in caplog.text
    assert PASSWORDS["ticker"] not in caplog.text


@pytest.mark.parametrize("role", ["app", "owner", "backup"])
def test_another_roles_dsn_is_refused(database: str, configuration: Path, role: str) -> None:
    write(configuration, ticker_dsn(database, role))

    code, out, errors = finish(start(configuration))

    assert (code, out) == (1, "")
    assert errors == "error: ticker_dsn does not connect as ticker"


@pytest.mark.parametrize(
    ("content", "said"),
    [(None, "cannot read ticker.toml"), ('ticker_dns = "s3cret"\n', "ticker_dsn is missing")],
    ids=["missing file", "wrong key"],
)
def test_a_wrong_configuration_says_which(configuration: Path, content: str | None, said: str) -> None:
    path = configuration / "ticker.toml"
    if content is None:
        path.unlink()
    else:
        path.write_text(content, encoding="utf-8")

    code, _, errors = finish(start(configuration))

    assert code == 1
    assert said in errors
    assert "s3cret" not in errors


def loaded_connection(configuration: Path, monkeypatch: pytest.MonkeyPatch, dsn: str, numbers: str = "") -> tuple:
    """The DSN the command connects with, from a `ticker.toml` with `numbers`."""
    write(configuration, dsn)
    with (configuration / "ticker.toml").open("a", encoding="utf-8") as file:
        file.write(numbers)
    monkeypatch.setenv("BRAIN_CONFIG_DIR", str(configuration))
    loaded = ticker.load_dsn()
    with psycopg.connect(loaded) as conn:
        shown = [conn.execute(f"SHOW {name}").fetchone()[0] for name in ("statement_timeout", "lock_timeout")]
        return conninfo_to_dict(loaded)["connect_timeout"], *shown, conn.execute("SHOW work_mem").fetchone()[0]


def test_the_connection_has_the_default_timeouts(
    database: str, configuration: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect_timeout, statement, lock, _ = loaded_connection(configuration, monkeypatch, ticker_dsn(database))

    assert (connect_timeout, statement, lock) == ("10", "30s", "10s")


def test_a_written_timeout_replaces_its_default(
    database: str, configuration: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    numbers = "statement_timeout_seconds = 5\n"

    _, statement, lock, _ = loaded_connection(configuration, monkeypatch, ticker_dsn(database), numbers)

    assert (statement, lock) == ("5s", "10s")


def test_the_dsns_own_options_are_kept(database: str, configuration: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dsn = make_conninfo(ticker_dsn(database), options="-c work_mem=7MB")

    _, statement, lock, work_mem = loaded_connection(configuration, monkeypatch, dsn)

    assert (statement, lock, work_mem) == ("30s", "10s", "7MB")


@pytest.mark.parametrize("key", ["connect_timeout_seconds", "statement_timeout_seconds", "lock_timeout_seconds"])
def test_a_timeout_out_of_range_is_named(database: str, configuration: Path, key: str) -> None:
    with (configuration / "ticker.toml").open("a", encoding="utf-8") as file:
        file.write(f"{key} = 0\n")

    code, out, errors = finish(start(configuration, "--once"))

    assert (code, out) == (1, "")
    assert errors == f"error: {key} is not a number from 0.001 to 86400 in ticker.toml"
