"""The encrypted copy of the database. The plain dump lives only in `work/`, and only during a run."""

import shutil
from datetime import timedelta
from pathlib import Path

from brain import pg_tools

WORK, COPIES = "work", "copies"
_DUMP = "brain.dump"
_PRIVATE_DIRECTORY, _PRIVATE_FILE = 0o700, 0o600


def make(dsn: str, public_key: str, state_dir: Path, name: str, timeout: timedelta) -> Path:
    """Dump, check and encrypt into `copies/name`. Raises ToolError or OSError and leaves no file of this run."""
    work, copies = state_dir / WORK, state_dir / COPIES
    empty_work(state_dir)
    _make_private(work)
    _make_private(copies)
    try:
        env = pg_tools.environment(dsn)
        dump, encrypted = work / _DUMP, work / name
        pg_tools.run(["pg_dump", "--no-password", "-Fc", "-f", str(dump)], env, timeout)
        pg_tools.run(["pg_restore", "--list", str(dump)], env, timeout)
        pg_tools.run(["age", "-r", public_key, "-o", str(encrypted), str(dump)], env, timeout)
        encrypted.chmod(_PRIVATE_FILE)
        return encrypted.replace(copies / name)
    finally:
        empty_work(state_dir)


def empty_work(state_dir: Path) -> None:
    """Remove `work/` and whatever plain file a killed run left in it."""
    work = state_dir / WORK
    if work.exists():
        shutil.rmtree(work)


def _make_private(directory: Path) -> None:
    directory.mkdir(mode=_PRIVATE_DIRECTORY, exist_ok=True)
    directory.chmod(_PRIVATE_DIRECTORY)
