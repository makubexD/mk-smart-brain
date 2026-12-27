"""Settings of the installation, secrets included, from a private directory outside any repository."""

import os
import stat
import tomllib
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

DIRECTORY_VARIABLE = "BRAIN_CONFIG_DIR"
# The range of a configured number. Less is a zero pause; far more overflows a `timedelta`.
MIN_NUMBER, MAX_NUMBER = 0.001, 86400


class ConfigError(Exception):
    """Says what is wrong and never holds a configured value."""


def check_private(path, label):
    if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ConfigError(f"{label} is open to group or others")


def is_in_repository(directory: Path) -> bool:
    return any((parent / ".git").exists() for parent in (directory, *directory.parents))


def _check_outside_repository(directory):
    if is_in_repository(directory):
        raise ConfigError("the configuration is inside a git repository")


def _read(name: str) -> dict[str, Any]:
    directory = os.environ.get(DIRECTORY_VARIABLE)
    if not directory:
        raise ConfigError(f"{DIRECTORY_VARIABLE} is not set")
    directory = Path(directory).resolve()
    path = directory / name
    _check_outside_repository(directory)
    # The file may be a link to somewhere else.
    _check_outside_repository(path.resolve().parent)
    try:
        check_private(directory, "the configuration directory")
        check_private(path, name)
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError:
        raise ConfigError(f"cannot read {name}") from None
    except ValueError:
        # The parser's own message may quote the file.
        raise ConfigError(f"{name} is not valid TOML") from None


def load(required, name="config.toml"):
    """The keys in `required` from the file `name`, each a text that is not empty, and nothing else."""
    values = _read(name)
    for key in required:
        value = values.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(f"{key} is missing, empty or not a text in {name}")
    return {key: values[key] for key in required}


def load_optional(keys: Iterable[str], name: str) -> dict[str, str]:
    """The keys from the file `name`, each a text; `""` for one not written."""
    values = _read(name)
    texts = {key: values.get(key, "") for key in keys}
    for key, value in texts.items():
        if not isinstance(value, str):
            raise ConfigError(f"{key} is not a text in {name}")
    return texts


def load_secret(key: str, variable: str, name: str) -> str:
    """The environment variable `variable`, else the key of the file `name`."""
    return os.environ.get(variable) or load([key], name)[key]


def load_numbers(defaults: Mapping[str, float], name: str) -> dict[str, float]:
    """The keys of `defaults` from the file `name`: each a number in range, its default when not written."""
    values = _read(name)
    numbers = {key: values.get(key, default) for key, default in defaults.items()}
    for key, value in numbers.items():
        # An exact type: bool is a subclass of int.
        if type(value) not in (int, float) or not MIN_NUMBER <= value <= MAX_NUMBER:
            raise ConfigError(f"{key} is not a number from {MIN_NUMBER} to {MAX_NUMBER} in {name}")
    return numbers


def load_flags(defaults: Mapping[str, bool], name: str) -> dict[str, bool]:
    """The keys of `defaults` from the file `name`: each true or false, its default when not written."""
    values = _read(name)
    flags = {key: values.get(key, default) for key, default in defaults.items()}
    for key, value in flags.items():
        if type(value) is not bool:
            raise ConfigError(f"{key} is not true or false in {name}")
    return flags
