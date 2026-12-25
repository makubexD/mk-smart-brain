"""What each process leaves for `jobs` to read: one JSON file per process, with codes and instants only."""

import json
import logging
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from brain.clock import Clock, require_aware
from brain.config import ConfigError

DIRECTORY_VARIABLE = "BRAIN_STATE_DIR"
LAST_CYCLE = "last_cycle"
PROBLEM = "problem"

log = logging.getLogger(__name__)


def directory() -> Path:
    value = os.environ.get(DIRECTORY_VARIABLE)
    if not value:
        raise ConfigError(f"{DIRECTORY_VARIABLE} is not set")
    path = Path(value)
    if not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
        raise ConfigError(f"{DIRECTORY_VARIABLE} is not a writable directory")
    return path


def _file(directory: Path, process: str) -> Path:
    return directory / f"{process}.json"


def read(directory: Path, process: str) -> dict[str, Any]:
    """Empty when there is nothing usable: the next change writes the file again."""
    try:
        values = json.loads(_file(directory, process).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return values if isinstance(values, dict) else {}


def instant(text: object) -> datetime | None:
    """The instant written as `text`; None for anything else, a time without its zone included."""
    if not isinstance(text, str):
        return None
    try:
        at = datetime.fromisoformat(text)
    except ValueError:
        return None
    return at if at.utcoffset() is not None else None


def _as_written(value):
    if isinstance(value, datetime):
        require_aware(value)
        return value.isoformat()
    return value


class Recorder:
    """The state of one process. It is held in memory, so a change stands even when the file cannot be written."""

    def __init__(self, directory: Path, process: str, clock: Clock) -> None:
        self._path = _file(directory, process)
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
        temporary = None
        try:
            # Beside the file, so that the replacement is atomic and a reader never sees half of it.
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=self._path.parent, suffix=".tmp", delete=False
            ) as file:
                temporary = Path(file.name)
                json.dump(self._values, file)
            temporary.replace(self._path)
        except OSError as error:
            # The type only: the message holds the path.
            log.warning("state file not written: %s", type(error).__name__)
            if temporary is not None:
                temporary.unlink(missing_ok=True)
