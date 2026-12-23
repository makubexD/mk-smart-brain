"""Settings of the installation, secrets included, from a private directory outside any repository."""

import os
import stat
import tomllib
from pathlib import Path

DIRECTORY_VARIABLE = "BRAIN_CONFIG_DIR"


class ConfigError(Exception):
    """Says what is wrong and never holds a configured value."""


def _check_private(path, label):
    if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ConfigError(f"{label} is open to group or others")


def _check_outside_repository(directory):
    if any((parent / ".git").exists() for parent in (directory, *directory.parents)):
        raise ConfigError("the configuration is inside a git repository")


def load(required):
    """The keys in `required` from config.toml, each a text that is not empty, and nothing else."""
    directory = os.environ.get(DIRECTORY_VARIABLE)
    if not directory:
        raise ConfigError(f"{DIRECTORY_VARIABLE} is not set")
    directory = Path(directory).resolve()
    path = directory / "config.toml"
    _check_outside_repository(directory)
    # The file may be a link to somewhere else.
    _check_outside_repository(path.resolve().parent)
    try:
        _check_private(directory, "the configuration directory")
        _check_private(path, "config.toml")
        values = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError:
        raise ConfigError("cannot read config.toml") from None
    except ValueError:
        # The parser's own message may quote the file.
        raise ConfigError("config.toml is not valid TOML") from None
    for key in required:
        value = values.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(f"{key} is missing, empty or not a text in config.toml")
    return {key: values[key] for key in required}
