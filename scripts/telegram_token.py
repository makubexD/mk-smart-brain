"""Store the Telegram bot token without showing it, then show your Telegram id.

Usage, after `deploy.sh init`, in your own terminal: `python3 scripts/telegram_token.py`

The token is typed hidden, checked with Telegram and written to the bot's and the sender's private
files under `BRAIN_HOME` (`~/brain`). It is never printed or passed on a command line. Run it again
to replace the token, then restart `bot` and `sender`. It names the bot the token belongs to
and stores it only after you say yes.
"""

import getpass
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.request
import warnings
from pathlib import Path

TOKEN_PATTERN = re.compile(r"[0-9]{5,20}:[A-Za-z0-9_-]{30,}")
TOKEN_LINE = re.compile(r"(?m)^bot_token[ \t]*=.*$")
CONFIG_FILES = ("bot/bot.toml", "sender/sender.toml")
# Named, so the formatter keeps a form that the system Python also reads.
UNREADABLE_REPLY = (OSError, ValueError, KeyError)


class TelegramRefused(Exception):
    """A call failed. It says why without the address, which holds the token."""


def call(token: str, method: str) -> object:
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/{method}", timeout=15) as reply:
            return json.load(reply)["result"]
    except urllib.error.HTTPError as error:
        raise TelegramRefused(f"status {error.code}") from None
    except urllib.error.URLError as error:
        # The reason is the system's own: no network, name not found, certificate.
        raise TelegramRefused(f"no connection: {error.reason}") from None
    except UNREADABLE_REPLY as error:
        # Its name only: the text of some of these repeats the address.
        raise TelegramRefused(type(error).__name__) from None


def config_paths() -> list[Path]:
    home = Path(os.environ.get("BRAIN_HOME") or "~/brain").expanduser()
    paths = [home / "config" / name for name in CONFIG_FILES]
    for path in paths:
        if not path.is_file() or len(TOKEN_LINE.findall(path.read_text("utf-8"))) != 1:
            raise SystemExit(f"{path}: needs one bot_token line. Run `deploy.sh init` first.")
    return paths


def store(path: Path, token: str) -> None:
    write_private(path, TOKEN_LINE.sub(f'bot_token = "{token}"', path.read_text("utf-8")))


def write_private(path: Path, text: str) -> None:
    """Replace the file in one step. The temporary file is made with mode 600."""
    path = path.resolve()  # a linked config file stays a link
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=".token-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
        Path(name).replace(path)
    finally:
        Path(name).unlink(missing_ok=True)


def private_senders(updates: object) -> dict[int, str]:
    """Who wrote to the bot in a private chat. Message text is never read."""
    senders = {}
    for update in updates if isinstance(updates, list) else []:
        message = update.get("message") or {}
        if (message.get("chat") or {}).get("type") == "private":
            sender = message["from"]
            senders[sender["id"]] = sender.get("username") or sender.get("first_name", "")
    return senders


def read_token() -> str:
    with warnings.catch_warnings():
        # Without a terminal `getpass` would echo what is typed: stop instead.
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass("Paste the bot token (not shown): ").strip()
        except getpass.GetPassWarning:
            raise SystemExit("Run this in a terminal of your own.") from None


def main() -> int:
    paths = config_paths()
    token = read_token()
    if not TOKEN_PATTERN.fullmatch(token):
        print("That does not look like a bot token. Nothing was written.")
        return 1
    try:
        bot = call(token, "getMe")
    except TelegramRefused as error:
        print(f"Could not check the token ({error}). Nothing was written.")
        return 1
    if input(f"This is the token of @{bot['username']}. Store it? [y/N] ").strip().lower() != "y":
        print("Nothing was written.")
        return 1
    for path in paths:
        store(path, token)
    print(f"Token stored for @{bot['username']}.")

    input("Send your bot a message in Telegram, then press Enter here: ")
    try:
        senders = private_senders(call(token, "getUpdates"))
    except TelegramRefused as error:
        # 409: the installed bot is already reading the messages.
        print(f"Could not read the messages ({error}). With status 409, stop `bot` first.")
        return 1
    if not senders:
        print("No message found. Send one and run this again. If the app runs, stop `bot` first.")
        return 1
    if len(senders) > 1:
        print("Several people have written to the bot. Take only the id beside your own name.")
    for sender_id, name in senders.items():
        # The sender chose the name: `!r` keeps control characters off the terminal.
        print(f"Telegram id: {sender_id}  ({name!r})")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except EOFError:
        sys.exit("Run this in a terminal of your own.")
