"""The only place that reads the current time. Everything else receives a clock or an instant."""

from datetime import UTC, datetime


def require_aware(at):
    """An instant without a zone would be read as whatever the database session is set to."""
    if at.utcoffset() is None:
        raise ValueError("the instant has no time zone")


class Clock:
    def now(self):
        """The current instant, aware and in UTC."""
        raise NotImplementedError


class SystemClock(Clock):
    def now(self):
        return datetime.now(UTC)


class FixedClock(Clock):
    """A clock for tests: it moves only when told."""

    def __init__(self, at):
        self.set(at)

    def set(self, at):
        if at.utcoffset() is None:
            raise ValueError("the time must have a zone")
        self._at = at.astimezone(UTC)

    def advance(self, by):
        self._at += by

    def now(self):
        return self._at
