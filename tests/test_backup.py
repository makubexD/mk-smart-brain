"""The remote and one whole run. The remote is a local directory."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from brain import backup, backup_remote, backup_schedule, pg_tools, run_state
from brain.config import ConfigError
from test_backup_files import TIMEOUT, Key, dsn, fake_tool, files_under, key, state  # noqa: F401  fixtures

NOW = datetime(2026, 12, 25, 8, 0, tzinfo=UTC)
NAME = "brain-20261225T080000Z.dump.age"
OLD = backup_schedule.name_for(NOW - timedelta(days=400))
OLD_PART = OLD + ".part"
FOREIGN = "notes.part"


@pytest.fixture
def config(dsn: str, key: Key, tmp_path: Path) -> backup.Config:  # noqa: F811
    return backup.Config(dsn, str(tmp_path / "remote"), key.public, 7, 90, TIMEOUT)


@pytest.fixture
def linked(state: Path) -> Path:  # noqa: F811
    (state / "rclone.conf").touch(mode=0o600)
    return state


def remote_of(config: backup.Config, state_dir: Path, kind: type = backup_remote.Remote) -> backup_remote.Remote:
    return kind(config.folder, state_dir / "rclone.conf", config.timeout)


def run(config: backup.Config, state_dir: Path, now: datetime = NOW, kind: type = backup_remote.Remote) -> int:
    return backup.run(config, state_dir, now, remote_of(config, state_dir, kind))


def put(directory: Path, *names: str) -> None:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in names:
        (directory / name).write_text("old")


def recorded(state_dir: Path) -> tuple:
    values = run_state.read(state_dir, "backup")
    return tuple(values.get(key) for key in ("backup_tried_at", "backup_ok_at", "backup_failed_at"))


def test_the_copy_arrives_with_its_final_name(config: backup.Config, linked: Path) -> None:
    size = run(config, linked)

    remote = Path(config.folder)
    assert files_under(remote) == [NAME]
    assert size == (remote / NAME).stat().st_size == (linked / "copies" / NAME).stat().st_size
    assert run_state.read(linked, "backup")["backup_ok_size"] == size


def test_old_copies_go_on_both_sides_after_a_good_run(config: backup.Config, linked: Path) -> None:
    remote = Path(config.folder)
    put(remote, OLD, OLD_PART, FOREIGN)
    put(linked / "copies", OLD, "notes.txt")

    run(config, linked)

    assert files_under(remote) == [NAME, FOREIGN]
    assert files_under(linked / "copies") == [NAME, "notes.txt"]


class FailingUpload(backup_remote.Remote):
    def upload(self, path: Path, name: str) -> None:
        raise pg_tools.ToolError("rclone", 1)


class ShortUpload(backup_remote.Remote):
    def upload(self, path: Path, name: str) -> None:
        short = path.with_name("short")
        short.write_bytes(path.read_bytes()[:-1])
        super().upload(short, name)
        short.unlink()


class WrongHash(backup_remote.Remote):
    def describe(self, name: str) -> tuple[int, str] | None:
        size, _md5 = super().describe(name)
        return size, "0" * 32


@pytest.mark.parametrize(
    ("kind", "error"),
    [(FailingUpload, pg_tools.ToolError), (ShortUpload, backup.NotVerified), (WrongHash, backup.NotVerified)],
)
def test_a_copy_not_verified_removes_nothing(
    config: backup.Config, linked: Path, kind: type, error: type[Exception]
) -> None:
    remote = Path(config.folder)
    put(remote, OLD, OLD_PART)
    put(linked / "copies", OLD)

    with pytest.raises(error):
        run(config, linked, kind=kind)

    assert {OLD, OLD_PART} <= set(files_under(remote)) and NAME not in files_under(remote)
    assert files_under(linked / "copies") == [OLD]
    assert recorded(linked) == (NOW.isoformat(), None, NOW.isoformat())


def test_a_dump_that_cannot_be_listed_uploads_nothing(
    config: backup.Config, linked: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_tool(tmp_path, monkeypatch, "pg_dump", 'echo garbage > "$out"\n')

    with pytest.raises(pg_tools.ToolError):
        run(config, linked)

    assert not Path(config.folder).exists()


class FailingRemoval(backup_remote.Remote):
    def remove(self, name: str) -> None:
        raise pg_tools.ToolError("rclone", 1)


def test_a_failing_removal_does_not_fail_the_run(config: backup.Config, linked: Path) -> None:
    put(Path(config.folder), OLD)
    put(linked / "copies", OLD)

    assert run(config, linked, kind=FailingRemoval) > 0

    assert files_under(Path(config.folder)) == [OLD, NAME]
    assert files_under(linked / "copies") == [NAME]
    assert recorded(linked) == (NOW.isoformat(), NOW.isoformat(), None)


def test_not_linked_writes_nothing(config: backup.Config, state: Path) -> None:  # noqa: F811
    with pytest.raises(backup.NotLinked):
        run(config, state)

    assert files_under(state) == [] and not Path(config.folder).exists()


def test_a_second_run_refuses_and_leaves_work_alone(config: backup.Config, linked: Path) -> None:
    put(linked / "work", "brain.dump")

    with backup.lock(linked) as held:
        assert held
        with pytest.raises(backup.AlreadyRunning):
            run(config, linked)
        backup.empty_work(linked)
        assert files_under(linked / "work") == ["brain.dump"]

    assert recorded(linked) == (None, None, None)
    backup.empty_work(linked)
    assert not (linked / "work").exists()


def test_a_run_no_longer_due_does_nothing(config: backup.Config, linked: Path) -> None:
    assert backup.run(config, linked, NOW, remote_of(config, linked), lambda: False) is None

    assert recorded(linked) == (None, None, None) and not Path(config.folder).exists()


def test_what_is_recorded_over_several_runs(config: backup.Config, linked: Path) -> None:
    hours = [NOW + timedelta(hours=number) for number in range(4)]
    stamps = [at.isoformat() for at in hours]
    broken = replace(config, public_key="age1nope")
    run(config, linked, hours[0])
    assert recorded(linked) == (stamps[0], stamps[0], None)

    for at in hours[1:3]:
        with pytest.raises(pg_tools.ToolError):
            run(broken, linked, at)

    assert recorded(linked) == (stamps[2], stamps[0], stamps[1])
    assert files_under(linked / "copies") == [NAME]

    run(config, linked, hours[3])

    assert recorded(linked) == (stamps[3], stamps[3], None)


def test_between_the_two_limits_the_newest_of_each_day_stays(config: backup.Config, linked: Path) -> None:
    def made(days: int, hour: int) -> str:
        return backup_schedule.name_for(NOW - timedelta(days=days, hours=-hour))

    recent = [made(3, 0), made(3, 1)]
    remote = Path(config.folder)
    put(remote, *recent, made(30, 0), made(30, 1), made(100, 0))

    run(config, linked)

    assert files_under(remote) == sorted([NAME, *recent, made(30, 1)])


def test_every_rclone_call_uses_the_linked_account(
    config: backup.Config, linked: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran, real = [], pg_tools.run

    def recording(arguments, env, timeout):
        if Path(arguments[0]).name == "rclone":
            ran.append(list(arguments))
        return real(arguments, env, timeout)

    monkeypatch.setattr(pg_tools, "run", recording)

    run(config, linked)

    assert ran
    for arguments in ran:
        assert arguments[arguments.index("--config") + 1] == str(linked / "rclone.conf")


def test_an_account_file_open_to_others_stops_the_run(config: backup.Config, linked: Path) -> None:
    (linked / "rclone.conf").chmod(0o640)

    with pytest.raises(ConfigError, match="rclone.conf is open to group or others"):
        run(config, linked)

    assert not Path(config.folder).exists() and recorded(linked)[2] is not None
