"""The Google account the copies go to."""

import contextlib
import json
import logging
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from brain import backup, run_state
from brain.clock import Clock
from brain.google_signin import Token

# Of `account.json`, the one state file that holds an address.
_STATE = "account"
_EMAIL = "email"
_PRIVATE_FILE = 0o600
_TEMPORARY = "account-new-"

log = logging.getLogger(__name__)


class OtherRemote(Exception):
    """The `rclone.conf` holds something else than the remote the bot writes, so it is left alone."""


@dataclass(frozen=True)
class Account:
    """A linked account. No account at all is None, not an `Account`."""

    by_hand: bool = False  # an `rclone.conf` the owner made
    email: str | None = field(default=None, repr=False)  # None when Google did not give it


def account(state_dir: Path) -> Account | None:
    """The linked account, or None. An `rclone.conf` with no `account.json` was made by hand."""
    if not backup.linked(state_dir):
        return None
    if not run_state.path_of(state_dir, _STATE).exists():
        return Account(by_hand=True)
    email = run_state.read(state_dir, _STATE).get(_EMAIL)
    return Account(email=email if isinstance(email, str) else None)


def other_remote(state_dir: Path, remote: str) -> bool:
    """Whether `rclone.conf` has any remote but `remote`, or cannot be read as remotes (an encrypted one)."""
    try:
        text = (state_dir / backup.RCLONE_CONFIG).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return False
    except OSError, UnicodeError:
        return True
    lines = [line.strip() for line in text.splitlines()]
    # Any other line that opens a bracket is another remote, or one `rclone` cannot read.
    brackets = {line for line in lines if line.startswith("[")}
    return brackets != {f"[{remote}]"} if brackets else any(lines)


def write(
    state_dir: Path,
    remote: str,
    client_id: str,
    client_secret: str,
    token: Token,
    email: str | None,
    clock: Clock,
) -> str | None:
    """Link the account and ask for a copy, whose id is returned. None, with nothing written, while a copy runs.

    An `OSError` leaves the old `rclone.conf`. Raises `OtherRemote`, or `ValueError` for a value with a line break.
    """
    _check_one_line(remote, client_id, client_secret, token.access, token.token_type, token.refresh)
    token_json = json.dumps(
        {
            "access_token": token.access,
            "token_type": token.token_type,
            "refresh_token": token.refresh,
            "expiry": token.expires_at.isoformat(),
        }
    )
    section = (
        f"[{remote}]\ntype = drive\nscope = drive.file\n"
        f"client_id = {client_id}\nclient_secret = {client_secret}\ntoken = {token_json}\n"
    )
    with backup.lock(state_dir) as held:
        if not held:
            return None
        if other_remote(state_dir, remote):
            raise OtherRemote
        config_file = state_dir / backup.RCLONE_CONFIG
        account_file = run_state.path_of(state_dir, _STATE)
        # A killed write leaves its file, with the token in it.
        for left in state_dir.glob(f"{_TEMPORARY}*"):
            left.unlink(missing_ok=True)
        written: list[Path] = []
        try:
            written.append(_beside(config_file, section))
            written.append(_beside(account_file, json.dumps({_EMAIL: email})))
            new_config, new_account = written
            # In this order no stop leaves the old address beside the new account.
            before = {path: _content(path) for path in (account_file, backup.request_file(state_dir))}
            account_file.unlink(missing_ok=True)
            try:
                request_id = backup.request(state_dir, clock)
                new_config.replace(config_file)
            except OSError:
                # The old account stays, so what was written for the new one is taken back.
                for path, content in before.items():
                    _restore(path, content)
                raise
            try:
                new_account.replace(account_file)
            except OSError as error:
                # The account is linked: only its address is not shown.
                log.warning("account address not written: %s", type(error).__name__)
            return request_id
        finally:
            for path in written:
                with contextlib.suppress(OSError):
                    path.unlink()


def _content(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError, UnicodeError:
        return None


def _restore(path: Path, content: str | None) -> None:
    """Put `path` back as it was, as far as it can be done."""
    try:
        if content is None:
            path.unlink(missing_ok=True)
        else:
            _beside(path, content).replace(path)
    except OSError as error:
        log.warning("state file not restored: %s", type(error).__name__)


def _check_one_line(*values: str) -> None:
    """A line break would add a key to the file."""
    if any(value.splitlines() != [value] for value in values):
        raise ValueError("a value of the account is empty or has a line break")


def _beside(target: Path, text: str) -> Path:
    """A private file beside `target`, on disk, ready to replace it."""
    handle, name = tempfile.mkstemp(dir=target.parent, prefix=_TEMPORARY, suffix=".tmp")
    path = Path(name)
    done = False
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            path.chmod(_PRIVATE_FILE)
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        done = True
    finally:
        if not done:
            path.unlink(missing_ok=True)
    return path
