"""Google's sign-in for TVs and limited input devices. No files and no chat.

The bodies hold codes, tokens and the address, so nothing of one is logged, shown by `repr` or kept in an exception.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import httpx

DEVICE_CODE_URL = "https://oauth2.googleapis.com/device/code"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 (an address, not a secret)
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
SCOPES = f"openid email {DRIVE_SCOPE}"
_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"
# Both set by the protocol.
_DEFAULT_INTERVAL_SECONDS = 5
_SLOW_DOWN_SECONDS = 5
_MAX_SECONDS = 1_000_000  # a longer span in a body is not believed
# `Refused.code` can be logged, so only these words of a body become one.
_ERRORS = ("access_denied", "expired_token", "invalid_client", "invalid_grant")

# Both can log a request, and one of them its headers.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.CRITICAL)


class Unreachable(Exception):
    """No answer to read: a transport error, a 5xx or an unexpected body."""


class BadClient(Exception):
    """Google does not accept the OAuth client."""


@dataclass(frozen=True)
class Pending:
    """A sign-in the user has not finished yet."""

    device_code: str = field(repr=False)
    user_code: str = field(repr=False)
    url: str = field(repr=False)
    interval: int  # seconds between two polls
    expires_at: datetime


@dataclass(frozen=True)
class Waiting:
    """The user has not answered."""


@dataclass(frozen=True)
class Slower:
    """Asked too often: wait `interval` seconds from now on."""

    interval: int


@dataclass(frozen=True)
class Token:
    access: str = field(repr=False)
    refresh: str = field(repr=False)
    token_type: str = field(repr=False)
    expires_at: datetime  # of the access token


@dataclass(frozen=True)
class Refused:
    code: str  # Google's error, "other", or "scope" when the Drive permission was not given


def start(client: httpx.Client, client_id: str, now: datetime, timeout: float) -> Pending:
    """Asks for a code the user types at `url`."""
    status, body = _post(client, DEVICE_CODE_URL, {"client_id": client_id, "scope": SCOPES}, timeout)
    if status != httpx.codes.OK:
        if body.get("error") == "invalid_client":
            raise BadClient
        raise Unreachable
    return Pending(
        _text(body, "device_code"),
        _text(body, "user_code"),
        _text(body, "verification_url"),
        _seconds(body, "interval", _DEFAULT_INTERVAL_SECONDS),
        now + timedelta(seconds=_seconds(body, "expires_in")),
    )


def poll(
    client: httpx.Client,
    client_id: str,
    client_secret: str,
    pending: Pending,
    now: datetime,
    timeout: float,
) -> Waiting | Slower | Token | Refused:
    """Asks once whether the user has answered."""
    form = {
        "client_id": client_id,
        "client_secret": client_secret,
        "device_code": pending.device_code,
        "grant_type": _GRANT_TYPE,
    }
    status, body = _post(client, TOKEN_URL, form, timeout)
    if status == httpx.codes.OK:
        token = Token(
            _text(body, "access_token"),
            _text(body, "refresh_token"),
            _text(body, "token_type"),
            now + timedelta(seconds=_seconds(body, "expires_in")),
        )
        # The consent page lets Drive be left unticked.
        granted = body.get("scope")
        if not isinstance(granted, str) or DRIVE_SCOPE not in granted.split():
            return Refused("scope")
        return token
    error = _text(body, "error")
    if error == "authorization_pending":
        return Waiting()
    if error == "slow_down":
        return Slower(pending.interval + _SLOW_DOWN_SECONDS)
    return Refused(error if error in _ERRORS else "other")


def email(client: httpx.Client, access_token: str, timeout: float) -> str | None:
    """The account's address. None for every failure, so a granted token is never lost."""
    try:
        response = client.get(USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"}, timeout=timeout)
        if response.status_code != httpx.codes.OK:
            return None
        body = response.json()
    except httpx.HTTPError, httpx.InvalidURL, ValueError:
        return None
    address = body.get("email") if isinstance(body, dict) else None
    return address if isinstance(address, str) and address else None


def _post(client: httpx.Client, url: str, form: dict[str, str], timeout: float) -> tuple[int, dict]:
    status, body = 0, None
    try:
        response = client.post(url, data=form, timeout=timeout)
        status, body = response.status_code, response.json()
    except httpx.HTTPError, httpx.InvalidURL, ValueError:
        pass  # raised below, so that the exception does not carry this one and its body
    if not isinstance(body, dict) or status >= httpx.codes.INTERNAL_SERVER_ERROR:
        raise Unreachable
    return status, body


def _text(body: dict, name: str) -> str:
    value = body.get(name)
    if not isinstance(value, str) or not value:
        raise Unreachable
    return value


def _seconds(body: dict, name: str, default: int | None = None) -> int:
    value = body.get(name, default)
    if type(value) is not int or not 0 < value <= _MAX_SECONDS:
        raise Unreachable
    return value
