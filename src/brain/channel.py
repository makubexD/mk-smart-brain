"""What `delivery` and a chat adapter say to each other (spec-delivery.md section 4). No database and no words."""

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol


@dataclass(frozen=True)
class Link:
    kind: str
    url: str = field(repr=False)  # may hold a phone or a title


@dataclass(frozen=True)
class Line:
    item_id: uuid.UUID | None
    outbox_id: uuid.UUID
    kind: str
    title: str = field(repr=False)  # titles and phones stay out of logs
    state: str  # live, below, done, dropped, skipped or snoozed
    late_since: datetime | None
    count: int
    owed: tuple[date, ...]  # the unpaid dates of a repeating bill
    links: tuple[Link, ...] = field(repr=False)
    again_at: datetime | None = None  # when a snoozed line comes back, in the user's zone
    again_year: int = 0  # the user's year now, when `again_at` is set


@dataclass(frozen=True)
class Message:
    kind: str
    lines: tuple[Line, ...]
    snooze_all: bool


@dataclass(frozen=True)
class Sent:
    provider_message_id: str


@dataclass(frozen=True)
class Wait:
    retry_after: int  # seconds


@dataclass(frozen=True)
class Transient:
    code: str


@dataclass(frozen=True)
class Misconfigured:
    code: str


@dataclass(frozen=True)
class Blocked:
    pass


@dataclass(frozen=True)
class Rejected:
    code: str


Answer = Sent | Wait | Transient | Misconfigured | Blocked | Rejected


class Channel(Protocol):
    """A chat. `code` in an answer is an id or a number, never the provider's text."""

    name: str

    def can_send(self, user_id: uuid.UUID) -> bool: ...

    def fits(self, message: Message) -> bool:
        """Whether it is short enough to be one message."""
        ...

    def send(self, user_id: uuid.UUID, message: Message) -> Answer: ...

    def edit(self, user_id: uuid.UUID, provider_message_id: str, message: Message) -> Answer: ...
