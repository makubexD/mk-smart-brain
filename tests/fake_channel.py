"""A channel that records what it is asked and answers what the test says."""

from itertools import count

from brain.channel import Rejected, Sent


class FakeChannel:
    name = "telegram"

    def __init__(self, *answers):
        self.answers = list(answers)  # given in order, before any `Sent`
        self.calls = []  # (what, user_id, provider_message_id, message)
        self.rejects = set()  # item ids: a send with one of them is rejected
        self.unreachable = set()  # user ids
        self.limit = None  # characters of titles in one message
        self.during_send = None  # called once the send is recorded
        self.crash = None  # a BaseException, raised once after recording
        self._ids = count(1)

    def can_send(self, user_id):
        return user_id not in self.unreachable

    def fits(self, message):
        return self.limit is None or sum(len(line.title) for line in message.lines) <= self.limit

    def send(self, user_id, message):
        self._record("send", user_id, None, message)
        if self.during_send:
            self.during_send()
        if self.rejects & {line.item_id for line in message.lines}:
            return Rejected("400")
        return self.answers.pop(0) if self.answers else Sent(str(next(self._ids)))

    def edit(self, user_id, provider_message_id, message):
        self._record("edit", user_id, provider_message_id, message)
        return self.answers.pop(0) if self.answers else Sent(provider_message_id)

    def _record(self, what, user_id, provider_message_id, message):
        self.calls.append((what, user_id, provider_message_id, message))
        if self.crash:
            crash, self.crash = self.crash, None
            raise crash
