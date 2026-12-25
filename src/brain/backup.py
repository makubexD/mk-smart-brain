"""One whole backup run (spec-operations.md section 3).

`backup.json` holds instants and a size. Logs carry error types and exit statuses only.
"""

import fcntl
import hashlib
import logging
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from brain import backup_files, backup_remote, backup_schedule, pg_tools, run_state
from brain.clock import FixedClock

log = logging.getLogger(__name__)

# The account: until the chat signs in, made once with `rclone config`.
RCLONE_CONFIG = "rclone.conf"
_LOCK = "backup.lock"
_STATE = "backup"
TRIED_AT, OK_AT, OK_SIZE, FAILED_AT = "backup_tried_at", "backup_ok_at", "backup_ok_size", "backup_failed_at"
_PART = ".part"


class NotLinked(Exception):
    """No account to copy to."""


class AlreadyRunning(Exception):
    """Another run holds the lock."""


class NotVerified(Exception):
    """The remote copy does not have the size and hash of the local one."""


@dataclass(frozen=True)
class Config:
    dsn: str = field(repr=False)
    folder: str = field(repr=False)
    public_key: str = field(repr=False)
    keep_all_days: float
    keep_daily_days: float
    timeout: timedelta


def linked(state_dir: Path) -> bool:
    return (state_dir / RCLONE_CONFIG).exists()


@contextmanager
def lock(state_dir: Path) -> Iterator[bool]:
    """Whether this caller holds the lock of backups until the block ends. It never waits."""
    with (state_dir / _LOCK).open("a") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def empty_work(state_dir: Path) -> None:
    """Remove what a killed run left unencrypted, unless a run is going on."""
    with lock(state_dir) as held:
        if held:
            backup_files.empty_work(state_dir)


def run(config: Config, state_dir: Path, now: datetime, remote: backup_remote.Remote) -> int:
    """Make, copy and verify a backup, then remove the old ones. Returns its size in bytes."""
    if not linked(state_dir):
        raise NotLinked
    with lock(state_dir) as held:
        if not held:
            raise AlreadyRunning
        # Loaded inside the lock, so it is the file's only writer.
        record = run_state.Recorder(state_dir, _STATE, FixedClock(now))
        record.update(**{TRIED_AT: now})
        done = False
        try:
            size = _copy(config, state_dir, backup_schedule.name_for(now), remote)
            done = True
        finally:
            if not done:
                record.update(**{FAILED_AT: record.get(FAILED_AT) or now.isoformat()})
        record.update(**{OK_AT: now, OK_SIZE: size, FAILED_AT: None})
        _remove_old(config, state_dir, now, remote)
        return size


def _copy(config: Config, state_dir: Path, name: str, remote: backup_remote.Remote) -> int:
    local = backup_files.make(config.dsn, config.public_key, state_dir, name, config.timeout)
    arrived = False
    try:
        with local.open("rb") as file:
            md5 = hashlib.file_digest(file, lambda: hashlib.md5(usedforsecurity=False)).hexdigest()
        size = local.stat().st_size
        remote.upload(local, name)
        if remote.describe(name + _PART) != (size, md5):
            raise NotVerified
        remote.rename(name + _PART, name)
        arrived = True
        return size
    finally:
        # An outage must not fill the disk with a copy per retry.
        if not arrived:
            local.unlink()


def _remove_old(config: Config, state_dir: Path, now: datetime, remote: backup_remote.Remote) -> None:
    """Each side on its own: a failure is logged and the run still counts."""
    copies = state_dir / backup_files.COPIES

    def old(names: Iterable[str]) -> set[str]:
        return backup_schedule.to_remove(names, now, config.keep_all_days, config.keep_daily_days)

    def remove_remote() -> None:
        names = remote.names()
        leftovers = {
            name for name in names if name.endswith(_PART) and backup_schedule.instant_of(name.removesuffix(_PART))
        }
        for name in old(names) | leftovers:
            remote.remove(name)

    def remove_local() -> None:
        for name in old(path.name for path in copies.iterdir()):
            (copies / name).unlink()

    _attempt(remove_remote)
    _attempt(remove_local)


def _attempt(removal: Callable[[], None]) -> None:
    try:
        removal()
    except (pg_tools.ToolError, OSError, ValueError) as error:
        log.warning("old copies not removed, error=%s", type(error).__name__)
