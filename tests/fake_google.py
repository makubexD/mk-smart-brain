"""Google's sign-in endpoints for tests: an `httpx.MockTransport` handler that records each call.

The answers are the documented examples of the flow for TVs and limited input devices. Every value is invented.
"""

from urllib.parse import parse_qs

import httpx

DEVICE_CODE = "4/4-GMMhmHCXhWEzkobqIHGG_EnNYYsAkukHspeYUk9E8"
USER_CODE = "GQVQ-JKEC"
VERIFICATION_URL = "https://www.google.com/device"
ACCESS_TOKEN = "1/fFAGRNJru1FTz70BzhT3Zg"
REFRESH_TOKEN = "1//xEoDL4iW3cxlI7yDbSRFYNG01kVKM2C-259HOF2aQbI"
EMAIL = "tu@example.com"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
GRANTED_SCOPE = f"openid https://www.googleapis.com/auth/userinfo.email {DRIVE_SCOPE}"


def device_code(**changes) -> httpx.Response:
    body = {
        "device_code": DEVICE_CODE,
        "user_code": USER_CODE,
        "verification_url": VERIFICATION_URL,
        "expires_in": 1800,
        "interval": 5,
    }
    return _answer(body, changes)


def token(**changes) -> httpx.Response:
    body = {
        "access_token": ACCESS_TOKEN,
        "expires_in": 3920,
        "scope": GRANTED_SCOPE,
        "token_type": "Bearer",
        "refresh_token": REFRESH_TOKEN,
    }
    return _answer(body, changes)


def error(status: int, code: str, description: str) -> httpx.Response:
    return httpx.Response(status, json={"error": code, "error_description": description})


def pending() -> httpx.Response:
    return error(428, "authorization_pending", "Precondition Required")


def slow_down() -> httpx.Response:
    return error(403, "slow_down", "Forbidden")


def userinfo(**changes) -> httpx.Response:
    return _answer({"sub": "110169484474386276334", "email": EMAIL, "email_verified": True}, changes)


def _answer(body: dict, changes: dict) -> httpx.Response:
    """The example with some fields changed; a field changed to None is left out."""
    body = {name: value for name, value in (body | changes).items() if value is not None}
    return httpx.Response(200, json=body)


class FakeGoogle:
    def __init__(self, *replies) -> None:
        self.calls = []  # (method, url, form fields, headers, timeout)
        self.replies = list(replies)  # `httpx.Response` or an exception, used in order

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        form = {name: values[0] for name, values in parse_qs(request.content.decode()).items()}
        timeout = request.extensions["timeout"]["read"]
        self.calls.append((request.method, str(request.url), form, request.headers, timeout))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply
