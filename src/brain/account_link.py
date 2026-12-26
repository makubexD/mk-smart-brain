"""The Google account the copies go to."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Account:
    """A linked account. No account at all is None, not an `Account`."""

    by_hand: bool = False  # an `rclone.conf` the owner made
    email: str | None = field(default=None, repr=False)  # None when Google did not give it
