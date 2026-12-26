"""The Google account the copies go to."""

from dataclasses import dataclass, field
from pathlib import Path

from brain import backup, run_state

# Of `account.json`, the one state file that holds an address.
_STATE = "account"
_EMAIL = "email"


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
