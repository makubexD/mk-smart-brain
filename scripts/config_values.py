"""Fill in the other values of the private configuration, without an editor.

Usage, after `deploy.sh init`, in your own terminal: `python3 scripts/config_values.py`

It asks for one value at a time. Enter keeps what the file has, so run it again for any of them,
then restart `bot` or `jobs`. Secrets are not shown while typed, and nothing is printed back.
The bot token has its own script, `telegram_token.py`.
"""

import getpass
import os
import re
import sys
import tomllib
import warnings
from dataclasses import dataclass
from pathlib import Path

from telegram_token import write_private

# `healthchecks.io` addresses, as `jobs.toml` takes them: https, no query, no trailing slash.
PING_ADDRESS = r"https://[^\s\"'\\?#]+[^\s\"'\\?#/]"


@dataclass(frozen=True)
class Value:
    file: str
    key: str
    label: str
    pattern: str
    hidden: bool = True


VALUES = (
    Value(
        "bot/bot.toml",
        "google_client_id",
        "Google TV client ID",
        r"[A-Za-z0-9_-]+\.apps\.googleusercontent\.com",
        hidden=False,
    ),
    Value("bot/bot.toml", "google_client_secret", "Google TV client secret", r"[A-Za-z0-9_-]{10,}"),
    Value("jobs/jobs.toml", "ping_vivo", "Check address: processes (optional)", PING_ADDRESS),
    Value("jobs/jobs.toml", "ping_telegram", "Check address: Telegram (optional)", PING_ADDRESS),
    Value("jobs/jobs.toml", "ping_copia", "Check address: backups (optional)", PING_ADDRESS),
    Value("jobs/jobs.toml", "ping_api", "Check address: API (optional)", PING_ADDRESS),
)


def with_value(text: str, key: str, value: str) -> str:
    """Return the file's text with `key` set: on its line, or added at the end."""
    line = f'{key} = "{value}"'
    changed, found = re.subn(rf"(?m)^{key}[ \t]*=.*$", lambda _: line, text)
    return changed if found else f"{text.rstrip()}\n{line}\n"


def ask(value: Value, current: str) -> str:
    """Return a well formed new value, or an empty string to keep the current one."""
    state = "set, Enter keeps it" if current else "empty, Enter skips it"
    prompt = f"{value.label} [{state}]: "
    while True:
        typed = (getpass.getpass(prompt) if value.hidden else input(prompt)).strip()
        if not typed or re.fullmatch(value.pattern, typed):
            return typed
        print("That does not look right. Paste it again, or press Enter.")


def main() -> int:
    home = Path(os.environ.get("BRAIN_HOME") or "~/brain").expanduser()
    with warnings.catch_warnings():
        # Without a terminal `getpass` would echo what is typed: stop instead.
        warnings.simplefilter("error", getpass.GetPassWarning)
        for value in VALUES:
            path = home / "config" / value.file
            if not path.is_file():
                print(f"{path} is missing. Run `deploy.sh init` first.")
                return 1
            text = path.read_text("utf-8")
            try:
                typed = ask(value, tomllib.loads(text).get(value.key, ""))
            except getpass.GetPassWarning:
                print("Run this in a terminal of your own.")
                return 1
            if typed:
                write_private(path, with_value(text, value.key, typed))
                print("  saved")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except EOFError:
        sys.exit("Run this in a terminal of your own.")
