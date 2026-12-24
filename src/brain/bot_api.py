"""One call to the Telegram Bot API, and its errors. No database and no words.

The URL holds the token, so no error here keeps the URL, Telegram's description or the transport's own exception.
"""

import logging
from typing import Any

import httpx

API_URL = "https://api.telegram.org"
DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_RETRY_AFTER_SECONDS = 30  # of a 429 that names no time
BAD_TOKEN_CODES = (401, 404)  # a wrong or revoked token

# Both log the URL of each request.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.CRITICAL)


class Refused(Exception):
    """Telegram answered `{"ok": false}`."""

    def __init__(self, code: int, retry_after: int | None = None, not_modified: bool = False) -> None:
        super().__init__(code, retry_after, not_modified)
        self.code = code
        self.retry_after = retry_after  # seconds
        self.not_modified = not_modified  # an edit that changed nothing


class Unreachable(Exception):
    """No answer to read: a transport error, a 5xx or an unexpected body."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code  # an exception class name or an HTTP status


class BotApi:
    def __init__(self, token: str, client: httpx.Client) -> None:
        self._base = f"{API_URL}/bot{token}/"
        self._client = client

    def call(self, method: str, params: dict | None = None, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> Any:
        try:
            response = self._client.post(self._base + method, json=params or {}, timeout=timeout)
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            raise Unreachable(type(error).__name__) from None
        status = str(response.status_code)
        if response.is_server_error:
            raise Unreachable(status)
        try:
            body = response.json()
        except ValueError:
            raise Unreachable(status) from None
        if isinstance(body, dict):
            if body.get("ok") is True and "result" in body:
                return body["result"]
            if body.get("ok") is False:
                raise _refusal(body, response.status_code)
        raise Unreachable(status)


def _refusal(body: dict, status: int) -> Refused:
    parameters = body.get("parameters") or {}
    return Refused(
        body.get("error_code", status),
        parameters.get("retry_after"),
        "message is not modified" in str(body.get("description", "")),
    )
