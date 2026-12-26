"""What each process leaves for `jobs` to read: one JSON file per process, with codes and instants only."""

import json
import logging
import os
import stat
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from brain.clock import Clock, require_aware
from brain.config import ConfigError, is_in_repository

DIRECTORY_VARIABLE = "BRAIN_STATE_DIR"
LAST_CYCLE = "last_cycle"
PROBLEM = "problem"
# The problem codes that stop Telegram.
BAD_TOKEN, CANNOT_SEND = "bad_token", "cannot_send"

log = logging.getLogger(__name__)


def directory() -> Path:
    value = os.environ.get(DIRECTORY_VARIABLE)
    if not value:
        raise ConfigError(f"{DIRECTORY_VARIABLE} is not set")
    path = Path(value)
    if not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
        raise ConfigError(f"{DIRECTORY_VARIABLE} is not a writable directory")
    # Another account could fake a cycle; a repository could publish the files.
    if path.stat().st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise ConfigError(f"{DIRECTORY_VARIABLE} is writable by group or others")
    if is_in_repository(path.resolve()):
        raise ConfigError(f"{DIRECTORY_VARIABLE} is inside a git repository")
    return path


def path_of(directory: Path, process: str) -> Path:
    return directory / f"{process}.json"


def read(directory: Path, process: str) -> dict[str, Any]:
    """Empty when there is nothing usable: the next change writes the file again."""
    try:
        values = json.loads(path_of(directory, process).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        # The type only: the message holds the path or the content.
        log.warning("state file of %s not read: %s", process, type(error).__name__)
        return {}
    if not isinstance(values, dict):
        log.warning("state file of %s not read: not an object", process)
        return {}
    return values


def instant(text: object) -> datetime | None:
    """The instant written as `text`; None for anything else, a time without its zone included."""
    if not isinstance(text, str):
        return None
    try:
        at = datetime.fromisoformat(text)
    except ValueError:
        return None
    return at if at.utcoffset() is not None else None


def _as_written(value: object) -> object:
    if isinstance(value, datetime):
        require_aware(value)
        return value.isoformat()
    return value


def write(directory: Path, process: str, values: dict[str, object]) -> None:
    """Replace the file of `process`; raises `OSError` when it cannot."""
    target = path_of(directory, process)
    written = {key: _as_written(value) for key, value in values.items()}
    # Beside the file, so that the replacement is atomic and a reader never sees half of it.
    file = tempfile.NamedTemporaryFile(  # noqa: SIM115  closed by the `with` below
        "w", encoding="utf-8", dir=target.parent, suffix=".tmp", delete=False
    )
    temporary = Path(file.name)
    try:
        with file:
            json.dump(written, file)
            # On disk before the rename, so that a power cut cannot leave an empty file.
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(target)
    finally:
        # Already gone after a replacement; left over after an error or an interrupt.
        temporary.unlink(missing_ok=True)


class Recorder:
    """The state of one process. It is held in memory, so a change stands even when the file cannot be written."""

    def __init__(self, directory: Path, process: str, clock: Clock) -> None:
        self.directory = directory
        self._process = process
        self._clock = clock
        self._values = read(directory, process)
        # A problem is what the last run saw: this one has not seen it yet.
        self.solved()

    def get(self, key: str) -> Any:
        return self._values.get(key)

    def update(self, **values: object) -> None:
        self._values.update({key: _as_written(value) for key, value in values.items()})
        self._write()

    def cycle(self) -> None:
        self.update(**{LAST_CYCLE: self._clock.now()})

    def problem(self, code: str) -> None:
        self.update(**{PROBLEM: code})

    def solved(self) -> None:
        if self._values.pop(PROBLEM, None) is not None:
            self._write()

    def _write(self) -> None:
        try:
            write(self.directory, self._process, self._values)
        except OSError as error:
            # The type only: the message holds the path.
            log.warning("state file not written: %s", type(error).__name__)
