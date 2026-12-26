"""`jobs` backs up and reports `copia` (B6, B16), and `python -m brain backup`. The remote is a local directory."""

import json
import logging
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import psycopg
import pytest

from brain import __main__ as cli
from brain import backup, backup_runs, jobs, run_state, settings
from brain.clock import FixedClock
from brain.config import ConfigError
from test_backup_files import TIMEOUT, Key, files_under, key, state  # noqa: F401  fixtures
from test_jobs import Pinged, client, pinged, run_passes, settings_for  # noqa: F401  fixtures
from test_sender import dsn as role_dsn

COPY = "https://hc-ping.example/s3cret-copia"
LIMA = ZoneInfo("America/Lima")
OWNER = uuid.UUID(int=7)


def lima(month: int, day: int, hour: int = 4) -> datetime:
    return datetime(2026, month, day, hour, tzinfo=LIMA)


# A Thursday at 04:00, an hour after the daily slot.
START = lima(12, 10)
HOUR = timedelta(hours=1)


@pytest.fixture
def admin(fresh_database: str):
    with psycopg.connect(fresh_database, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO app_user (id, display_name, is_owner, timezone, created_at)"
            " VALUES (%s, 'Test', true, 'America/Lima', %s)",
            [OWNER, START],
        )
        yield conn


@dataclass
class World:
    database: str
    state: Path
    remote: Path
    key: Key
    admin: psycopg.Connection
    client: httpx.Client
    pinged: Pinged
    clock: FixedClock

    def settings(self, public_key: str | None = None) -> jobs.Config:
        backup_dsn = role_dsn(self.database, "backup")
        copies = backup.Config(backup_dsn, str(self.remote), public_key or self.key.public, 7, 90, TIMEOUT)
        return replace(settings_for(backup_dsn, vivo="", telegram=""), ping_copia=COPY, backup=copies)

    def pass_at(self, at: datetime, public_key: str | None = None) -> str | None:
        """One `jobs --once`. What `copia` was told: `good`, `fail` or None for no ping."""
        self.clock.set(at)
        self.pinged.requests.clear()
        jobs.run(self.settings(public_key), self.clock, {}, self.client, once=True)
        said = {(): None, (COPY,): "good", (f"{COPY}/fail",): "fail"}
        return said[tuple(self.pinged.addresses)]

    def choose(self, frequency: str) -> None:
        settings.registry.set_value(self.admin, OWNER, "backup_frequency", frequency, START)

    def copies(self) -> int:
        return len(files_under(self.remote))


@pytest.fixture
def world(fresh_database, state, tmp_path, key, admin, client, pinged, monkeypatch) -> World:
    monkeypatch.setenv("BRAIN_STATE_DIR", str(state))
    (state / "rclone.conf").touch(mode=0o600)
    return World(fresh_database, state, tmp_path / "remote", key, admin, client, pinged, FixedClock(START))


BAD = "age1nope"


def test_a_due_run_happens_once_until_the_next_slot(world: World) -> None:
    for at, copies in ((START, 1), (START + HOUR, 1), (lima(12, 11, 2), 1), (lima(12, 11, 3), 2)):
        assert (world.pass_at(at), world.copies()) == ("good", copies)


def test_a_run_missed_while_off_happens_once(world: World) -> None:
    world.pass_at(START)

    assert world.pass_at(lima(12, 13)) == "good"
    world.pass_at(lima(12, 13, 5))

    assert world.copies() == 2


def test_never_makes_no_backup_and_is_good(world: World) -> None:
    world.choose("never")

    assert world.pass_at(START) == "good"
    assert world.copies() == 0


def test_with_no_account_linked_copia_fails_and_nothing_runs(world: World) -> None:
    (world.state / "rclone.conf").unlink()

    assert world.pass_at(START) == "fail"
    assert not world.remote.exists() and not (world.state / "backup.json").exists()


def test_failing_fails_after_the_grace_and_a_good_run_recovers(world: World) -> None:
    said = [world.pass_at(START + hours * HOUR, BAD) for hours in (0, 23, 25)]

    assert said == ["good", "good", "fail"]
    assert world.pass_at(START + 26 * HOUR) == "good"


def test_a_slow_run_does_not_stop_the_pings_and_no_second_one_starts(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    release, calls = threading.Event(), []

    def slow(*arguments):
        calls.append(arguments)
        release.wait(30)

    monkeypatch.setattr(backup, "run", slow)
    try:
        run_passes(world.settings(), world.clock, world.client, monkeypatch, 3)
        assert world.pinged.addresses == [COPY] * 3
        assert len(calls) == 1
    finally:
        release.set()


def test_leaving_never_with_an_old_copy_does_not_fail(world: World) -> None:
    world.pass_at(START)
    world.choose("never")
    world.pass_at(lima(12, 20))
    world.choose("daily")

    assert world.pass_at(lima(12, 25), BAD) == "good"


def test_a_monthly_choice_with_a_copy_since_the_first_is_good(world: World) -> None:
    world.pass_at(START)
    for at in (lima(12, 11), lima(12, 14)):
        world.pass_at(at, BAD)
    world.choose("monthly")

    assert world.pass_at(lima(12, 15), BAD) == "good"
    assert json.loads((world.state / "jobs.json").read_text())["backup_due_since"] is None


def test_instants_ahead_of_the_clock(world: World) -> None:
    ahead = lima(12, 30).isoformat()
    (world.state / "backup.json").write_text(json.dumps({"backup_ok_at": ahead}))
    (world.state / "jobs.json").write_text(json.dumps({"backup_due_since": ahead}))

    assert world.pass_at(START, BAD) == "good"
    assert json.loads((world.state / "backup.json").read_text())["backup_tried_at"]
    assert world.pass_at(START + 25 * HOUR, BAD) == "fail"


def test_two_passes_a_day_apart_with_working_runs_never_fail(world: World) -> None:
    assert [world.pass_at(START), world.pass_at(START + 25 * HOUR)] == ["good", "good"]
    assert world.copies() == 2


def test_a_run_by_the_command_while_jobs_was_stopped_counts(world: World) -> None:
    world.pass_at(START, BAD)
    config = world.settings().backup
    backup.run(config, world.state, START + 30 * HOUR, backup.remote_of(config, world.state))

    assert world.pass_at(START + 60 * HOUR, BAD) == "good"


def test_a_run_by_the_command_is_not_repeated(world: World) -> None:
    config = world.settings().backup
    backup.run(config, world.state, START, backup.remote_of(config, world.state))

    world.pass_at(START + HOUR)

    assert world.copies() == 1


def test_the_owners_time_is_used(world: World) -> None:
    settings.registry.set_value(world.admin, OWNER, "backup_time", time(5, 0), START)
    world.pass_at(START)
    world.pass_at(lima(12, 10, 5))

    assert world.copies() == 2


def test_a_disabled_owner_has_no_run_and_no_ping(world: World) -> None:
    world.admin.execute("UPDATE app_user SET status = 'disabled' WHERE id = %s", [OWNER])

    assert world.pass_at(START) is None
    assert world.copies() == 0


def test_a_plain_file_is_gone_when_jobs_starts(world: World) -> None:
    world.choose("never")
    (world.state / "work").mkdir(mode=0o700)
    (world.state / "work" / "brain.dump").write_text("plain")

    world.pass_at(START)

    assert not (world.state / "work").exists()


def test_no_log_line_or_repr_holds_the_folder_or_the_key(world: World, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    world.pass_at(START, "age1secretkey")
    world.pass_at(START + HOUR)

    said = caplog.text + repr(world.settings()) + repr(world.settings().backup)
    assert "backup failed, error=ToolError, tool=age" in said
    for secret in (str(world.remote), world.key.public, "age1secretkey"):
        assert secret not in said


@pytest.mark.parametrize("missing", ["backup_folder", "backup_public_key"])
def test_a_missing_key_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str) -> None:
    values = {"backup_dsn": "x", "backup_folder": "x", "backup_public_key": "x"}
    del values[missing]
    configure(tmp_path, monkeypatch, values)

    with pytest.raises(ConfigError, match=missing):
        jobs.load_config()


def configure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, values: dict[str, str]) -> None:
    directory = tmp_path / "config"
    directory.mkdir(mode=0o700)
    path = directory / "jobs.toml"
    path.write_text("".join(f"{name} = {json.dumps(value)}\n" for name, value in values.items()))
    path.chmod(0o600)
    monkeypatch.setenv("BRAIN_CONFIG_DIR", str(directory))


def test_the_backup_command(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    (world.state / "rclone.conf").write_text("[t]\ntype = local\n")
    values = {"backup_dsn": role_dsn(world.database, "backup"), "backup_folder": f"t:{world.remote}"}
    configure(tmp_path, monkeypatch, {**values, "backup_public_key": world.key.public})
    monkeypatch.setattr(cli.logging, "basicConfig", lambda **kwargs: None)

    assert cli.main(["backup"]) == 0
    assert capsys.readouterr().out.startswith("backed up: ")
    assert world.copies() == 1

    with backup.lock(world.state):
        assert cli.main(["backup"]) == 1
    assert "another backup is running" in capsys.readouterr().err

    (world.state / "rclone.conf").unlink()
    assert cli.main(["backup"]) == 1
    assert "no account is linked" in capsys.readouterr().err


def test_a_run_finished_just_before_the_lock_is_not_repeated(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The command ends between the pass finding a backup due and the run taking the lock."""
    real = backup.lock
    taken = []

    @contextmanager
    def after_the_command(state_dir: Path):
        with real(state_dir) as held:
            taken.append(held)
            # The first is `empty_work` when `jobs` starts.
            if len(taken) == 2:
                (state_dir / "backup.json").write_text(json.dumps({"backup_ok_at": START.isoformat()}))
            yield held

    monkeypatch.setattr(backup, "lock", after_the_command)

    assert world.pass_at(START) == "good"
    assert len(taken) == 2 and world.copies() == 0


def test_a_refused_setting_is_logged_with_its_reason(world: World, caplog: pytest.LogCaptureFixture) -> None:
    (world.state / "rclone.conf").chmod(0o640)

    world.pass_at(START)

    assert "backup failed, rclone.conf is open to group or others" in caplog.text


def test_the_retry_pause_counts_from_the_end_of_a_failed_run(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    tries = []

    def fails_slowly(*args):
        tries.append(world.clock.now())
        world.clock.advance(timedelta(minutes=30))
        raise backup.NotVerified

    monkeypatch.setattr(backup, "_copy", fails_slowly)
    config = world.settings()
    runs = backup_runs.Runs(config.backup, config.backup_grace, config.backup_retry, world.state, world.clock)
    schedule = backup_runs.Schedule("daily", time(3), LIMA)

    def check_at(minutes: int) -> int:
        at = START + timedelta(minutes=minutes)
        world.clock.set(at)
        runs.check(schedule, at, wait=True)
        return len(tries)

    assert [check_at(minutes) for minutes in (0, 31, 59, 60)] == [1, 1, 1, 2]
    failed_at = run_state.read(world.state, backup.STATE)[backup.FAILED_AT]
    assert run_state.instant(failed_at) == START
    # A pass that began before the second run failed, and reaches the due check after it.
    runs.check(schedule, START + timedelta(minutes=75), wait=True)
    assert len(tries) == 2
