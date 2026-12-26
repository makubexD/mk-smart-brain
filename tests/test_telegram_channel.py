"""The Telegram channel against the fake Bot API."""

import uuid

import httpx
import pytest

from brain import channel, delivery
from brain.bot_api import BotApi
from brain.channel import Line, Message
from brain.clock import FixedClock
from brain.telegram_channel import TelegramChannel
from conftest import connect
from fake_bot_api import FakeBotApi
from seed import SEEDS
from test_delivery_due import (  # noqa: F401  `admin` and the like are fixtures
    EVENING,
    Queue,
    admin,
    conn,
    create,
    no_holidays,
    queue,
    user,
)  # fmt: skip
from test_delivery_send import RETRY

TIMEOUT = 5.0


@pytest.fixture
def fake():
    return FakeBotApi()


@pytest.fixture
def chat(fake, database):
    with fake.client() as client:
        yield TelegramChannel(BotApi("123:invented-token", client), lambda: connect(database, "app"), TIMEOUT)


@pytest.fixture
def chat_id(admin, user):
    external_id = str(uuid.uuid4().int % 10**9)
    admin.execute(
        "INSERT INTO user_identity (user_id, channel, external_id, linked_at) VALUES (%s, 'telegram', %s, now())",
        [user, external_id],
    )
    return external_id


def message_of(item_id, row_id, title="Foco"):
    line = Line(item_id, row_id, "reminder", title, "live", None, 1, (), ())
    return Message("reminder", (line,), False)


@pytest.fixture
def message(conn, user, queue):
    item_id = create(conn, user)
    return message_of(item_id, queue.row(item_id))


def refusal(code, description="invented", **extra):
    return httpx.Response(code, json={"ok": False, "error_code": code, "description": description, **extra})


def test_a_send_gives_the_message_id(fake, chat, chat_id, user, message):
    assert chat.send(user, message) == channel.Sent("1")

    ((method, params),) = fake.calls
    assert (method, params["chat_id"], params["text"]) == ("sendMessage", chat_id, "Foco")
    buttons = params["reply_markup"]["inline_keyboard"][0]
    assert [button["text"] for button in buttons] == ["✓ Hecho", "1 hora", "Mañana", "Más"]
    assert "parse_mode" not in params


def test_an_edit_names_the_message_and_the_chat(fake, chat, chat_id, user, message):
    assert chat.edit(user, "41", message) == channel.Sent("41")

    ((method, params),) = fake.calls
    assert (method, params["chat_id"], params["message_id"]) == ("editMessageText", chat_id, 41)
    assert params["text"] == "Foco"


@pytest.mark.parametrize(
    "reply, answer",
    [
        (refusal(429, parameters={"retry_after": 7}), channel.Wait(7)),
        (refusal(429), channel.Wait(30)),
        (refusal(401), channel.Misconfigured("401")),
        (refusal(404), channel.Misconfigured("404")),
        (refusal(403), channel.Blocked()),
        (refusal(400, "Bad Request: chat not found"), channel.Rejected("400")),
        (refusal(400, "Bad Request: message is not modified"), channel.Rejected("400")),
        (httpx.Response(502), channel.Transient("502")),
        (httpx.ConnectTimeout("invented"), channel.Transient("ConnectTimeout")),
    ],
)
def test_a_send_answers_what_the_api_did(fake, chat, chat_id, user, message, reply, answer):
    fake.replies = [reply]

    assert chat.send(user, message) == answer


def test_an_edit_that_changes_nothing_is_sent(fake, chat, chat_id, user, message):
    fake.replies = [refusal(400, "Bad Request: message is not modified")]

    assert chat.edit(user, "41", message) == channel.Sent("41")


def test_an_edit_that_is_refused_is_rejected(fake, chat, chat_id, user, message):
    fake.replies = [refusal(400, "Bad Request: message to edit not found")]

    assert chat.edit(user, "41", message) == channel.Rejected("400")


def test_only_a_user_with_an_identity_can_be_sent_to(chat, chat_id, user, admin):
    other = uuid.uuid4()
    SEEDS["app_user"](admin, other)

    assert chat.can_send(user)
    assert not chat.can_send(other)


def test_what_does_not_fit_one_message_is_said(chat):
    assert chat.fits(message_of(uuid.uuid4(), uuid.uuid4(), "a" * 4096))
    assert not chat.fits(message_of(uuid.uuid4(), uuid.uuid4(), "a" * 4097))


def test_the_sender_sends_a_due_reminder_through_it(fake, chat, chat_id, conn, user, queue):
    row = queue.row(create(conn, user))

    delivery.send_next(conn, user, FixedClock(EVENING), chat, {}, RETRY)

    assert [method for method, _ in fake.calls] == ["sendMessage"]
    assert queue.stored(row)[0] == "sent"
