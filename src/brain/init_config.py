"""The first configuration of an installation, with generated passwords (`init-config`)."""

import os
import re
import secrets
import tomllib
from pathlib import Path

from brain.config import ConfigError, is_in_repository

_HOST, _DATABASE = "db", "brain"
# The directory under `config/` of each example: each process mounts its own and nothing else.
_DIRECTORIES = {"config": "admin", "bot": "bot", "ticker": "ticker", "sender": "sender", "jobs": "jobs", "api": "api"}
_DB_FILE = "config/db/superuser_password"
# Written by the processes, so empty at the start.
_EMPTY = ("state", "download")
_EMPTY_DSN = re.compile(r'^(\w+)_dsn = ""$', re.MULTILINE)


def run(home: Path, examples: Path) -> str:
    """Write every configuration file under `home`, or none. Returns which ones still need values."""
    home = home.resolve()
    if is_in_repository(home):
        raise ConfigError("the configuration would be inside a git repository")
    passwords: dict[str, str] = {}

    def password(role: str) -> str:
        return passwords.setdefault(role, secrets.token_urlsafe(32))

    def dsn(found: re.Match) -> str:
        role = "postgres" if found[1] == "superuser" else found[1]
        return f'{found[1]}_dsn = "host={_HOST} dbname={_DATABASE} user={role} password={password(role)}"'

    contents = {}
    for name, directory in _DIRECTORIES.items():
        example = f"{name}.example.toml"
        try:
            text = (examples / example).read_text(encoding="utf-8")
        except OSError:
            raise ConfigError(f"cannot read {example}") from None
        contents[f"config/{directory}/{name}.toml"] = _EMPTY_DSN.sub(dsn, text)
    needing = [path for path, text in contents.items() if "" in tomllib.loads(text).values()]
    contents[_DB_FILE] = password("postgres")

    for path in contents:
        if os.path.lexists(home / path):
            raise ConfigError(f"{path} is already there; nothing was written")
    for directory in (*(Path(path).parent for path in contents), *map(Path, _EMPTY)):
        _make_private(home, directory)
    for path, text in contents.items():
        _write_private(home / path, text)
    return "\n".join([f"configuration written in {home}", "these still need values:", *(f"  {p}" for p in needing)])


def _make_private(home: Path, directory: Path) -> None:
    # Each level by itself: the parents that `mkdir` makes on the way get the umask's mode.
    for part in (Path(), *reversed(directory.parents[:-1]), directory):
        (home / part).mkdir(parents=True, exist_ok=True)
        (home / part).chmod(0o700)


def _write_private(path: Path, text: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        os.fchmod(file.fileno(), 0o600)
        file.write(text)
