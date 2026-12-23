"""Settings of the installation, secrets included, from a private directory outside any repository."""

import os
import stat
import tomllib
from pathlib import Path

DIRECTORY_VARIABLE = "BRAIN_CONFIG_DIR"


class ConfigError(Exception):
    """Says what is wrong and never holds a configured value."""


def _check_private(path, label):
    if path.stat().st_mode & (stat.S_IRGRP | stat.S_IROTH):
        raise ConfigError(f"{label} can be read by group or others")


def load(required):
    """The contents of config.toml, with every key in `required` present and not empty."""
    directory = os.environ.get(DIRECTORY_VARIABLE)
    if not directory:
        raise ConfigError(f"{DIRECTORY_VARIABLE} is not set")
    directory = Path(directory).resolve()
    if any((parent / ".git").exists() for parent in (directory, *directory.parents)):
        raise ConfigError("the configuration directory is inside a git repository")
    path = directory / "config.toml"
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
        if not str(values.get(key, "")).strip():
            raise ConfigError(f"{key} is missing or empty in config.toml")
    return values
