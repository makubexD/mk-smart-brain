import logging

import httpx
import pytest

from brain.bot_api import BotApi, Refused, Unreachable
from fake_bot_api import FakeBotApi

TOKEN = "123:invented-token"


@pytest.fixture
def fake():
    return FakeBotApi()


@pytest.fixture
def api(fake):
    with fake.client() as client:
        yield BotApi(TOKEN, client)


def refusal(code, description="invented", **extra):
    body = {"ok": False, "error_code": code, "description": description, **extra}
    return httpx.Response(code, json=body)


def assert_no_token(error, caplog):
    assert TOKEN not in str(error)
    assert TOKEN not in repr(error)
    assert error.__cause__ is None
    assert error.__context__ is None or error.__suppress_context__
    assert TOKEN not in caplog.text


def test_success_returns_the_result(fake, api):
    assert api.call("sendMessage", {"chat_id": 1, "text": "hola"}) == {"message_id": 1}
    assert fake.calls == [("sendMessage", {"chat_id": 1, "text": "hola"})]


def test_the_call_is_a_post_to_the_bot_url_with_its_timeout():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"ok": True, "result": True})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        api = BotApi(TOKEN, client)
        api.call("getMe")
        api.call("getUpdates", {"offset": 2}, timeout=60.0)
    assert seen[0].method == "POST"
    assert str(seen[0].url) == f"https://api.telegram.org/bot{TOKEN}/getMe"
    assert seen[0].extensions["timeout"]["read"] == 10.0
    assert seen[1].extensions["timeout"]["read"] == 60.0


def test_updates_are_served_from_the_offset(fake, api):
    fake.updates = [{"update_id": 1}, {"update_id": 2}]
    assert api.call("getUpdates", {"offset": 2}) == [{"update_id": 2}]


def test_429_gives_the_retry_after(fake, api, caplog):
    fake.replies = [refusal(429, parameters={"retry_after": 7})]
    with pytest.raises(Refused) as caught:
        api.call("sendMessage")
    assert (caught.value.code, caught.value.retry_after) == (429, 7)
    assert not caught.value.not_modified
    assert_no_token(caught.value, caplog)


@pytest.mark.parametrize("code", [401, 403, 400])
def test_a_refusal_keeps_its_code_and_not_the_description(fake, api, caplog, code):
    caplog.set_level(logging.DEBUG)
    fake.replies = [refusal(code, f"bad {TOKEN} invented words")]
    with pytest.raises(Refused) as caught:
        api.call("sendMessage")
    assert (caught.value.code, caught.value.retry_after) == (code, None)
    assert "invented words" not in str(caught.value) + repr(caught.value)
    assert_no_token(caught.value, caplog)


def test_message_is_not_modified_is_marked(fake, api):
    fake.replies = [refusal(400, "Bad Request: message is not modified: same content")]
    with pytest.raises(Refused) as caught:
        api.call("editMessageText")
    assert caught.value.not_modified


@pytest.mark.parametrize(
    "reply, code",
    [
        (httpx.Response(502, text="Bad Gateway"), "502"),
        (httpx.Response(500, json={"ok": False, "error_code": 500}), "500"),
        (httpx.ReadTimeout(f"timed out: bot{TOKEN}"), "ReadTimeout"),
        (httpx.ConnectError(f"refused: bot{TOKEN}"), "ConnectError"),
        (httpx.Response(200, text="<html>"), "200"),
        (httpx.Response(200, json=[1]), "200"),
        (httpx.Response(200, json={"ok": True}), "200"),
    ],
)
def test_what_is_not_an_answer_is_unreachable(fake, api, caplog, reply, code):
    caplog.set_level(logging.DEBUG)
    fake.replies = [reply]
    with pytest.raises(Unreachable) as caught:
        api.call("sendMessage")
    assert caught.value.code == code
    assert_no_token(caught.value, caplog)


def test_a_call_logs_no_token_at_debug(api, caplog):
    caplog.set_level(logging.DEBUG)
    api.call("sendMessage")
    assert TOKEN not in caplog.text
