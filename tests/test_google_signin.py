import logging
import traceback
from datetime import UTC, datetime, timedelta

import httpx
import pytest

import fake_google
from brain import google_signin
from brain.google_signin import Pending, Refused, Slower, Token, Unreachable, Waiting
from fake_google import FakeGoogle

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
CLIENT_ID = "invented-id.apps.googleusercontent.com"
CLIENT_SECRET = "invented-client-secret"
SECRETS = (
    CLIENT_SECRET,
    fake_google.DEVICE_CODE,
    fake_google.USER_CODE,
    fake_google.ACCESS_TOKEN,
    fake_google.REFRESH_TOKEN,
    fake_google.EMAIL,
)
PENDING = Pending(fake_google.DEVICE_CODE, fake_google.USER_CODE, fake_google.VERIFICATION_URL, 5, NOW)

# Answers that are not what was expected, for `start` and for `poll`.
UNEXPECTED = [
    httpx.ConnectError(fake_google.DEVICE_CODE),
    httpx.ReadTimeout("invented"),
    httpx.Response(500, json={"error": "internal_failure"}),
    httpx.Response(200, text=fake_google.ACCESS_TOKEN),
    httpx.Response(200, json=[fake_google.ACCESS_TOKEN]),
    httpx.Response(403, json={"error_code": "rate_limit_exceeded"}),
]


def start(*replies):
    fake = FakeGoogle(*replies)
    return fake, google_signin.start(fake.client(), CLIENT_ID, NOW, 7.0)


def poll(*replies):
    fake = FakeGoogle(*replies)
    return fake, google_signin.poll(fake.client(), CLIENT_ID, CLIENT_SECRET, PENDING, NOW, 7.0)


def test_start_asks_for_a_code() -> None:
    fake, pending = start(fake_google.device_code())
    assert pending == Pending(
        fake_google.DEVICE_CODE,
        fake_google.USER_CODE,
        fake_google.VERIFICATION_URL,
        5,
        NOW + timedelta(seconds=1800),
    )
    [(method, url, form, _, timeout)] = fake.calls
    assert (method, url, timeout) == ("POST", "https://oauth2.googleapis.com/device/code", 7.0)
    assert form == {"client_id": CLIENT_ID, "scope": f"openid email {fake_google.DRIVE_SCOPE}"}


def test_no_interval_is_five_seconds() -> None:
    assert start(fake_google.device_code(interval=None))[1].interval == 5


@pytest.mark.parametrize(
    "reply",
    [
        *UNEXPECTED,
        fake_google.device_code(device_code=None),
        fake_google.device_code(user_code=""),
        fake_google.device_code(verification_url=None),
        fake_google.device_code(expires_in=None),
        fake_google.device_code(expires_in=10**20),
        fake_google.device_code(interval="5"),
    ],
)
def test_start_with_an_unexpected_answer(reply) -> None:
    with pytest.raises(Unreachable):
        start(reply)


def test_start_with_a_client_google_does_not_accept() -> None:
    with pytest.raises(google_signin.BadClient):
        start(fake_google.error(401, "invalid_client", "invented"))


def test_poll_sends_the_device_code() -> None:
    fake, result = poll(fake_google.token())
    assert result == Token(fake_google.ACCESS_TOKEN, fake_google.REFRESH_TOKEN, "Bearer", NOW + timedelta(seconds=3920))
    [(method, url, form, _, timeout)] = fake.calls
    assert (method, url, timeout) == ("POST", "https://oauth2.googleapis.com/token", 7.0)
    assert form == {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "device_code": fake_google.DEVICE_CODE,
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
    }


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (fake_google.pending(), Waiting()),
        (fake_google.slow_down(), Slower(10)),
        (fake_google.error(403, "access_denied", "Forbidden"), Refused("access_denied")),
        (fake_google.error(401, "invalid_client", "Unauthorized"), Refused("invalid_client")),
        (fake_google.error(400, "invalid_grant", "Bad Request"), Refused("invalid_grant")),
        (fake_google.error(400, fake_google.DEVICE_CODE, "invented"), Refused("other")),
        (fake_google.token(scope="openid https://www.googleapis.com/auth/userinfo.email"), Refused("scope")),
        (fake_google.token(scope=f"{fake_google.DRIVE_SCOPE}.readonly"), Refused("scope")),
        (fake_google.token(scope=None), Refused("scope")),
    ],
)
def test_poll_answers(reply, expected) -> None:
    assert poll(reply)[1] == expected


@pytest.mark.parametrize(
    "reply",
    [
        *UNEXPECTED,
        fake_google.token(refresh_token=None),
        fake_google.token(access_token=None),
        fake_google.token(token_type=None),
        fake_google.token(expires_in="3920"),
    ],
)
def test_poll_with_an_unexpected_answer(reply) -> None:
    with pytest.raises(Unreachable):
        poll(reply)


def test_the_address() -> None:
    fake = FakeGoogle(fake_google.userinfo())
    assert google_signin.email(fake.client(), fake_google.ACCESS_TOKEN, 7.0) == fake_google.EMAIL
    [(method, url, _, headers, timeout)] = fake.calls
    assert (method, url, timeout) == ("GET", "https://openidconnect.googleapis.com/v1/userinfo", 7.0)
    assert headers["Authorization"] == f"Bearer {fake_google.ACCESS_TOKEN}"


@pytest.mark.parametrize(
    "reply",
    [
        *UNEXPECTED,
        fake_google.error(401, "invalid_token", "invented"),
        fake_google.userinfo(email=None),
        fake_google.userinfo(email=""),
        fake_google.userinfo(email=7),
    ],
)
def test_no_address(reply) -> None:
    fake = FakeGoogle(reply)
    assert google_signin.email(fake.client(), fake_google.ACCESS_TOKEN, 7.0) is None


def test_no_secret_is_shown(caplog) -> None:
    caplog.set_level(logging.DEBUG)
    pending = start(fake_google.device_code())[1]
    token = poll(fake_google.token())[1]
    shown = [repr(pending), repr(token)]
    for call, reply in [(start, UNEXPECTED[0]), (poll, UNEXPECTED[0]), (poll, UNEXPECTED[3])]:
        with pytest.raises(Unreachable) as caught:
            call(reply)
        shown.append("".join(traceback.format_exception(caught.value)))
        assert caught.value.__context__ is None
    google_signin.email(FakeGoogle(UNEXPECTED[3]).client(), fake_google.ACCESS_TOKEN, 7.0)
    shown.append(caplog.text)
    for secret in SECRETS:
        assert not any(secret in text for text in shown)
