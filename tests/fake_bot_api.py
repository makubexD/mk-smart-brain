"""The Bot API for tests: an `httpx.MockTransport` handler that records each call."""

import json
from itertools import count

import httpx


class FakeBotApi:
    def __init__(self) -> None:
        self.calls = []  # (method, params)
        self.replies = []  # `httpx.Response` or an exception, used in order before any `ok`
        self.updates = []  # what `getUpdates` serves
        self._ids = count(1)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        params = json.loads(request.content)
        self.calls.append((method, params))
        if self.replies:
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        if method == "getUpdates":
            offset = params.get("offset", 0)
            result = [update for update in self.updates if update["update_id"] >= offset]
        else:
            result = {"message_id": next(self._ids)}
        return httpx.Response(200, json={"ok": True, "result": result})
