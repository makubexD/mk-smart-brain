"""One whole backup run (spec-operations.md section 3).

`backup.json` holds instants and a size. Logs carry error types and exit statuses only.
"""

import fcntl
import hashlib
import logging
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from brain import backup_files, backup_remote, backup_schedule, pg_tools, run_state
from brain.clock import Clock, FixedClock
from brain.config import check_private

log = logging.getLogger(__name__)

# The account: until the chat signs in, made once with `rclone config`.
RCLONE_CONFIG = "rclone.conf"
_LOCK = "backup.lock"
STATE = "backup"  # of `backup.json`
TRIED_AT, OK_AT, OK_SIZE, FAILED_AT = "backup_tried_at", "backup_ok_at", "backup_ok_size", "backup_failed_at"
# `backup_request.json`: what `bot` asks of `jobs`. `backup.json` says which request was tried and how it ended.
_REQUEST, _REQUEST_ID, _REQUESTED_AT = "backup_request", "id", "at"
REQUEST_TRIED, REQUEST_DONE, REQUEST_OK = "backup_request_tried", "backup_request_done", "backup_request_ok"
_PART = ".part"


class NotLinked(Exception):
    """No account to copy to."""

    def __init__(self) -> None:
        super().__init__("no account is linked: make rclone.conf in BRAIN_STATE_DIR")


class AlreadyRunning(Exception):
    """Another run holds the lock."""

    def __init__(self) -> None:
        super().__init__("another backup is running")


class NotVerified(Exception):
    """The remote copy does not have the size and hash of the local one."""

    def __init__(self) -> None:
        super().__init__("the remote copy is not the same as the local one")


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


def remote_of(config: Config, state_dir: Path) -> backup_remote.Remote:
    return backup_remote.Remote(config.folder, state_dir / RCLONE_CONFIG, config.timeout)


def request(state_dir: Path, clock: Clock) -> str:
    """Ask for a copy now, and return the id of the request. Raises `OSError` when it cannot be written."""
    request_id = uuid.uuid4().hex
    run_state.write(state_dir, _REQUEST, {_REQUEST_ID: request_id, _REQUESTED_AT: clock.now()})
    return request_id


def request_file(state_dir: Path) -> Path:
    return run_state.path_of(state_dir, _REQUEST)


def requested(state_dir: Path) -> str | None:
    """The id of the request that no run has ended yet, or None."""
    request_id = run_state.read(state_dir, _REQUEST).get(_REQUEST_ID)
    if not isinstance(request_id, str) or not request_id:
        return None
    return None if finished(state_dir) == request_id else request_id


def finished(state_dir: Path) -> str | None:
    """The id of the last request a run has ended, or None."""
    return run_state.read(state_dir, STATE).get(REQUEST_DONE)


def run(
    config: Config,
    state_dir: Path,
    now: datetime,
    remote: backup_remote.Remote,
    still_due: Callable[[], bool] | None = None,
    request: str | None = None,
) -> int | None:
    """Make, copy and verify a backup, then remove the old ones. Returns its size in bytes.

    With `still_due`, asked once the lock is held, returns None and does nothing when it says no.
    `request` is the id this run answers: its end is written with the instant of the success or the failure.
    """
    if not linked(state_dir):
        raise NotLinked
    with lock(state_dir) as held:
        if not held:
            raise AlreadyRunning
        if still_due is not None and not still_due():
            return None
        # Loaded inside the lock, so it is the file's only writer.
        record = run_state.Recorder(state_dir, STATE, FixedClock(now))
        record.update(**{TRIED_AT: now}, **({} if request is None else {REQUEST_TRIED: request}))

        def ended(ok: bool) -> dict[str, object]:
            return {} if request is None else {REQUEST_DONE: request, REQUEST_OK: ok}

        done = False
        try:
            size = _copy(config, state_dir, backup_schedule.name_for(now), remote)
            done = True
        finally:
            if not done:
                record.update(**{FAILED_AT: record.get(FAILED_AT) or now.isoformat()}, **ended(False))
        record.update(**{OK_AT: now, OK_SIZE: size, FAILED_AT: None}, **ended(True))
        _remove_old(config, state_dir, now, remote)
        return size


def _copy(config: Config, state_dir: Path, name: str, remote: backup_remote.Remote) -> int:
    # It holds the account's token.
    check_private(state_dir / RCLONE_CONFIG, RCLONE_CONFIG)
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
