"""The update loop against the fake Bot API: who is answered, and when an update is confirmed."""

import logging
import uuid
from collections.abc import Callable
from datetime import date

import httpx
import psycopg
import pytest

from brain import bot, prompts, screen_text, texts
from brain.bot_api import BotApi, Unreachable
from brain.clock import FixedClock
from conftest import connect
from fake_bot_api import FakeBotApi
from test_delivery_due import EVENING, admin, conn, user  # noqa: F401  fixtures

SECRET = "Secreto"
NOT_SAVED = "No pude guardar ese mensaje. Vuelve a escribirlo."
TAP_FAILED = "No pude hacer eso. Inténtalo otra vez."


class Handlers:
    def __init__(self):
        self.seen = []  # ids of the messages and callbacks handled
        self.errors = []  # raised in order, before any answer
        self.outgoing = bot.Outgoing((bot.Call("sendMessage", {"chat_id": 1, "text": "ok"}),), "listo")

    def message(self, conn, user_id, message):
        return self._handle(conn, message["message_id"])

    def tap(self, conn, user_id, callback):
        return self._handle(conn, callback["id"])

    def _handle(self, conn, update):
        self.seen.append(update)
        if self.errors:
            error = self.errors.pop(0)
            if error:
                raise error
        return self.outgoing


class Stop(Exception):
    pass


@pytest.fixture
def fake():
    return FakeBotApi()


@pytest.fixture
def handlers():
    return Handlers()


# This year and the next, so that no notice of missing holidays is sent.
LISTED = {date(year, 1, 1): "invented" for year in (2026, 2027)}


@pytest.fixture
def make(fake, handlers, database):
    with fake.client() as client:

        def make(open_conn=lambda: connect(database, "app")):
            config = bot.Config(long_poll_seconds=30, update_tries=3, send_timeout_seconds=10)
            api = BotApi("123:invented-token", client)
            return bot.Bot(api, open_conn, FixedClock(EVENING), None, LISTED, config, handlers)

        yield make


@pytest.fixture
def sender_id(admin, user):
    external_id = uuid.uuid4().int % 10**9
    admin.execute(
        "INSERT INTO user_identity (user_id, channel, external_id, linked_at) VALUES (%s, 'telegram', %s, now())",
        [user, str(external_id)],
    )
    return external_id


def message(update_id, sender_id, chat_type="private", text=SECRET):
    chat = {"id": sender_id, "type": chat_type}
    sent = int(EVENING.timestamp())
    body = {"message_id": update_id * 10, "date": sent, "from": {"id": sender_id}, "chat": chat, "text": text}
    return {"update_id": update_id, "message": body}


def tap(update_id, sender_id, chat_type="private"):
    body = {"message_id": 1, "chat": {"id": sender_id, "type": chat_type}}
    callback = {"id": f"cb{update_id}", "from": {"id": sender_id}, "message": body, "data": "b"}
    return {"update_id": update_id, "callback_query": callback}


def methods(fake):
    return [method for method, _ in fake.calls if method != "getUpdates"]


def sent_texts(fake):
    return [params["text"] for method, params in fake.calls if method == "sendMessage"]


def refusal(code, **extra):
    return httpx.Response(code, json={"ok": False, "error_code": code, "description": "invented", **extra})


def updates(*each):
    return httpx.Response(200, json={"ok": True, "result": list(each)})


# The answer to `setMyCommands`, which `run` calls before it polls.
MENU_SET = httpx.Response(200, json={"ok": True, "result": True})


def test_it_asks_for_messages_and_taps_from_the_offset(fake, make):
    assert make().poll_once(5) == 5

    ((method, params),) = fake.calls
    assert method == "getUpdates"
    assert params == {"offset": 5, "timeout": 30, "allowed_updates": ["message", "callback_query"]}


def test_a_message_is_handled_answered_and_confirmed(fake, make, handlers, sender_id):
    fake.updates = [message(1, sender_id)]

    assert make().poll_once(0) == 2

    assert handlers.seen == [10]
    assert sent_texts(fake) == ["ok"]


def test_a_tap_is_answered_before_its_edits(fake, make, handlers, sender_id):
    fake.updates = [tap(1, sender_id)]

    assert make().poll_once(0) == 2

    assert methods(fake) == ["answerCallbackQuery", "sendMessage"]
    assert fake.calls[1][1] == {"callback_query_id": "cb1", "text": "listo"}


def test_a_failed_answer_of_a_tap_is_ignored(fake, make, sender_id):
    fake.replies = [updates(tap(1, sender_id)), refusal(400)]

    assert make().poll_once(0) == 2

    assert methods(fake) == ["answerCallbackQuery", "sendMessage"]


@pytest.mark.parametrize("who", ["stranger", "group", "group tap", "disabled", "edited"])
def test_what_is_not_answered_is_confirmed(fake, make, handlers, admin, user, sender_id, who):
    update = {
        "stranger": message(1, 999_999_999_999),
        "group": message(1, sender_id, "group"),
        "group tap": tap(1, sender_id, "supergroup"),
        "disabled": message(1, sender_id),
        "edited": {"update_id": 1, "edited_message": message(1, sender_id)["message"]},
    }[who]
    if who == "disabled":
        admin.execute("UPDATE app_user SET status = 'disabled' WHERE id = %s", [user])
    fake.updates = [update]

    assert make().poll_once(0) == 2

    assert (handlers.seen, methods(fake)) == ([], [])


def test_an_update_of_a_known_user_clears_the_block(fake, make, admin, user, sender_id):
    admin.execute("UPDATE user_identity SET blocked_at = now() WHERE user_id = %s", [user])
    fake.updates = [message(1, sender_id)]

    make().poll_once(0)

    query = "SELECT blocked_at FROM user_identity WHERE user_id = %s"
    assert admin.execute(query, [user]).fetchone() == (None,)


def test_an_update_that_always_fails_is_given_up_and_the_next_one_handled(fake, make, handlers, sender_id, caplog):
    fake.updates = [message(1, sender_id), message(2, sender_id)]
    handlers.errors = [RuntimeError(SECRET)] * 3
    loop = make()

    assert [loop.poll_once(0), loop.poll_once(0)] == [0, 0]
    assert sent_texts(fake) == []
    assert loop.poll_once(0) == 3

    assert handlers.seen == [10, 10, 10, 20]
    assert sent_texts(fake) == [NOT_SAVED, "ok"]
    assert SECRET not in caplog.text
    assert "RuntimeError" in caplog.text


def test_a_tap_that_always_fails_is_told_in_its_answer(fake, make, handlers, sender_id):
    fake.updates = [tap(1, sender_id)]
    handlers.errors = [psycopg.errors.QueryCanceled()] * 3
    loop = make()

    assert [loop.poll_once(0) for _ in range(3)] == [0, 0, 2]

    assert methods(fake) == ["answerCallbackQuery"]
    assert fake.calls[-1][1]["text"] == TAP_FAILED


def test_a_broken_connection_confirms_nothing_and_each_update_is_handled_once(
    fake, make, handlers, database, sender_id
):
    fake.updates = [message(1, sender_id), message(2, sender_id)]
    opened = []

    def open_conn():
        opened.append(connect(database, "app"))
        return opened[-1]

    class Breaks(psycopg.OperationalError):
        pass

    def message_of(conn, user_id, body):
        if body["message_id"] == 20 and len(opened) == 1:
            conn.close()
            raise Breaks
        return Handlers.message(handlers, conn, user_id, body)

    handlers.message = message_of
    loop = make(open_conn)

    with pytest.raises(Breaks):
        loop.poll_once(0)
    assert loop.poll_once(0) == 3

    assert handlers.seen == [10, 20]
    assert len(opened) == 2


def test_a_connection_that_cannot_be_opened_asks_for_nothing(fake, make):
    def refused():
        raise psycopg.OperationalError("refused")

    with pytest.raises(psycopg.OperationalError):
        make(refused).poll_once(0)

    assert fake.calls == []


@pytest.mark.parametrize("reply", [httpx.Response(502), refusal(401), refusal(404), refusal(429)])
def test_a_send_that_may_pass_later_confirms_nothing(fake, make, handlers, sender_id, reply):
    fake.replies = [updates(message(1, sender_id)), reply]

    with pytest.raises((Unreachable, bot.Refused)):
        make().poll_once(0)


@pytest.mark.parametrize("code", [400, 403])
def test_a_refused_reply_confirms_the_update(fake, make, sender_id, code):
    fake.replies = [updates(message(1, sender_id)), refusal(code)]

    assert make().poll_once(0) == 2

    assert sent_texts(fake) == ["ok"]


def test_a_new_bot_handles_an_unconfirmed_update_again(fake, make, handlers, sender_id):
    fake.updates = [message(1, sender_id)]

    make().poll_once(0)
    make().poll_once(0)

    assert handlers.seen == [10, 10]


def test_a_repeated_update_is_handled_once(fake, make, handlers, sender_id):
    fake.updates = [message(1, sender_id)]
    loop = make()

    assert [loop.poll_once(0), loop.poll_once(0)] == [2, 2]

    assert handlers.seen == [10]


def run_until_stopped(loop, monkeypatch, pauses_to_take):
    """The pauses `run` asked for."""
    pauses = []

    def sleep(seconds):
        pauses.append(seconds)
        if len(pauses) == pauses_to_take:
            raise Stop

    monkeypatch.setattr(bot.time, "sleep", sleep)
    with pytest.raises(Stop):
        loop.run()
    return pauses


def test_a_refused_get_updates_backs_off(fake, make, monkeypatch, caplog):
    fake.replies = [MENU_SET] + [refusal(409)] * 8

    pauses = run_until_stopped(make(), monkeypatch, 8)

    assert pauses == [1, 2, 4, 8, 16, 32, 60, 60]
    assert "409" in caplog.text


def test_a_429_waits_and_is_not_counted(fake, make, handlers, sender_id, monkeypatch):
    fake.updates = [message(1, sender_id)]
    limited = refusal(429, parameters={"retry_after": 7})
    fake.replies = (
        [MENU_SET]
        + [updates(message(1, sender_id)), limited] * 3
        + [
            updates(message(1, sender_id)),
            httpx.Response(200, json={"ok": True, "result": {"message_id": 1}}),
            refusal(409),
        ]
    )

    pauses = run_until_stopped(make(), monkeypatch, 4)

    assert pauses == [7, 7, 7, 1]
    assert handlers.seen == [10] * 4
    assert sent_texts(fake) == ["ok"] * 4


def test_the_menu_is_set_once_before_polling(
    fake: FakeBotApi, make: Callable[..., bot.Bot], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake.replies = [MENU_SET] + [refusal(409)] * 2

    run_until_stopped(make(), monkeypatch, 2)

    assert [method for method, _ in fake.calls] == ["setMyCommands", "getUpdates", "getUpdates"]
    commands = fake.calls[0][1]["commands"]
    assert [each["command"] for each in commands] == list(screen_text.COMMANDS)
    assert commands[0] == {"command": "hoy", "description": "Lo de hoy"}


@pytest.mark.parametrize("failure", [refusal(400), httpx.ConnectError("lost")], ids=["refused", "unreachable"])
def test_a_menu_that_cannot_be_set_does_not_stop_the_bot(
    fake: FakeBotApi,
    make: Callable[..., bot.Bot],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failure: httpx.Response | Exception,
) -> None:
    fake.replies = [failure] + [refusal(409)]

    run_until_stopped(make(), monkeypatch, 1)

    assert [method for method, _ in fake.calls] == ["setMyCommands", "getUpdates"]
    assert "command menu not set" in caplog.text


def test_the_logs_hold_no_message_text(fake, make, sender_id, caplog):
    caplog.set_level(logging.DEBUG, logger="brain")
    fake.replies = [updates(message(1, sender_id)), refusal(400)]

    make().poll_once(0)

    assert SECRET not in caplog.text
    assert "400" in caplog.text


def question_of(admin, user):
    """A question about a new item of the user."""
    item_id = uuid.uuid4()
    admin.execute(
        "INSERT INTO item (id, user_id, title, created_at, updated_at) VALUES (%s, %s, 'Pagar', %s, %s)",
        [item_id, user, EVENING, EVENING],
    )
    return prompts.Question("title", "¿Título?", item_id=item_id, seen=4)


def prompts_of(admin, user):
    query = "SELECT provider_message_id, kind, item_id, seen FROM bot_prompt WHERE user_id = %s"
    return admin.execute(query, [user]).fetchall()


def test_a_question_is_sent_after_the_tap_is_answered_and_kept(fake, make, handlers, admin, user, sender_id):
    question = question_of(admin, user)
    handlers.outgoing = bot.Outgoing(toast="listo", asks=(question,))
    fake.updates = [tap(1, sender_id)]

    make().poll_once(0)

    assert methods(fake) == ["answerCallbackQuery", "sendMessage"]
    assert fake.calls[-1][1] == {
        "chat_id": sender_id,
        "text": "¿Título?\n(o escribe «cancelar»)",
        "reply_markup": {"force_reply": True},
    }
    # The fake numbers every call, so the answer of the tap took 1.
    assert prompts_of(admin, user) == [("2", "title", question.item_id, 4)]


def test_a_refused_question_is_not_kept(fake, make, handlers, admin, user, sender_id):
    handlers.outgoing = bot.Outgoing(asks=(question_of(admin, user),))
    fake.replies = [updates(message(1, sender_id)), refusal(400)]

    assert make().poll_once(0) == 2

    assert prompts_of(admin, user) == []


def test_the_hint_of_a_question_follows_the_cancel_words(monkeypatch, tmp_path):
    changed = tmp_path / "es.toml"
    words = texts.ES.read_text(encoding="utf-8")
    changed.write_text(
        words.replace('cancel_words = "cancelar"', 'cancel_words = "olvida, cancelar"'), encoding="utf-8"
    )
    monkeypatch.setattr(texts.texts, "_path", changed)

    assert prompts.hinted("¿Título?") == "¿Título?\n(o escribe «olvida»)"
    assert prompts.is_cancel("olvida") and prompts.is_cancel("cancelar")
