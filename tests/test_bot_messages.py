"""A typed message to the bot: what is captured, when it is read from, and what comes back."""

from datetime import timedelta

import pytest

from brain import bot
from brain.bot_api import BotApi
from brain.clock import FixedClock
from conftest import connect
from fake_bot_api import FakeBotApi
from test_bot_updates import message, sender_id, sent_texts  # noqa: F401  fixtures
from test_delivery_due import EVENING, admin, conn, user  # noqa: F401  fixtures

NO_FILES = "Todavía no guardo archivos"
HELP_START = "Escribe lo que quieras recordar"


@pytest.fixture
def fake():
    return FakeBotApi()


@pytest.fixture
def make(fake, database):
    with fake.client() as client:
        bots = []

        def make():
            config = bot.Config(long_poll_seconds=30, update_tries=3, send_timeout_seconds=10)
            clock = FixedClock(EVENING)
            made = bot.Bot(
                BotApi("123:invented-token", client),
                lambda: connect(database, "app"),
                clock,
                None,
                {},
                config,
                bot.ChatHandlers(clock, {}),
            )
            bots.append(made)
            return made

        yield make
        for made in bots:
            made.close()


def written(sender_id, text, sent=EVENING, update_id=1, **extra):
    update = message(update_id, sender_id, text=text)
    update["message"] |= {"date": int(sent.timestamp()), **extra}
    if text is None:
        del update["message"]["text"]
    return update


def titles(admin, user):
    return [title for (title,) in admin.execute("SELECT title FROM item WHERE user_id = %s", [user])]


def days(admin, user):
    query = "SELECT coalesce(first_day, at::date) FROM item_date WHERE user_id = %s"
    return [day for (day,) in admin.execute(query, [user])]


def test_tomorrow_is_counted_from_when_it_was_sent(make, fake, admin, user, sender_id):
    sent = EVENING - timedelta(days=1)
    fake.updates = [written(sender_id, "pagar la luz mañana", sent)]

    make().poll_once(0)

    assert days(admin, user) == [sent.date() + timedelta(days=1)]


def test_a_time_already_past_raises_nothing(make, fake, admin, user, sender_id):
    sent = EVENING - timedelta(days=2)
    fake.updates = [written(sender_id, "llamar a la oficina hoy a las 9 de la mañana", sent)]

    make().poll_once(0)

    assert len(titles(admin, user)) == 1
    assert sent_texts(fake)[0].startswith("Guardado:")


def test_the_same_update_twice_is_one_item_and_one_reply(make, fake, admin, user, sender_id):
    fake.updates = [written(sender_id, "comprar pan")]
    listener = make()

    listener.poll_once(0)
    listener.poll_once(0)

    assert titles(admin, user) == ["comprar pan"]
    assert sent_texts(fake) == ["Guardado: comprar pan"]


def test_after_a_restart_the_same_update_gets_the_same_reply(make, fake, admin, user, sender_id):
    fake.updates = [written(sender_id, "comprar pan")]

    make().poll_once(0)
    make().poll_once(0)

    assert titles(admin, user) == ["comprar pan"]
    assert sent_texts(fake) == ["Guardado: comprar pan"] * 2


def test_the_reply_carries_its_buttons(make, fake, sender_id):
    fake.updates = [written(sender_id, "pagar la luz antes de mañana")]

    make().poll_once(0)

    [(_, params)] = [call for call in fake.calls if call[0] == "sendMessage"]
    assert params["chat_id"] == sender_id
    assert params["reply_markup"]["inline_keyboard"][0][0]["text"] == "✕ Fecha"


def test_a_forwarded_message_is_captured_without_its_origin(make, fake, admin, user, sender_id):
    origin = {"type": "hidden_user", "sender_user_name": "Secreto"}
    fake.updates = [written(sender_id, "comprar pan", forward_origin=origin)]

    make().poll_once(0)

    assert titles(admin, user) == ["comprar pan"]


@pytest.mark.parametrize("kind", ["photo", "voice", "audio", "video", "sticker", "document"])
def test_a_file_without_a_caption_is_not_saved(make, fake, admin, user, sender_id, kind):
    fake.updates = [written(sender_id, None, **{kind: {}})]

    make().poll_once(0)

    assert titles(admin, user) == []
    assert sent_texts(fake) == [NO_FILES]


def test_the_caption_of_a_photo_is_captured(make, fake, admin, user, sender_id):
    fake.updates = [written(sender_id, None, photo=[], caption="comprar pan")]

    make().poll_once(0)

    assert titles(admin, user) == ["comprar pan"]
    assert sent_texts(fake) == [NO_FILES, "Guardado: comprar pan"]


def test_a_contact_is_a_file_not_kept(make, fake, admin, user, sender_id):
    fake.updates = [written(sender_id, None, contact={})]

    make().poll_once(0)

    assert (titles(admin, user), sent_texts(fake)) == ([], [NO_FILES])


def test_a_command_is_not_captured(make, fake, admin, user, sender_id):
    fake.updates = [written(sender_id, "/x comprar pan")]

    make().poll_once(0)

    assert titles(admin, user) == []
    assert sent_texts(fake)[0].startswith(HELP_START)


def test_a_question_is_answered_and_nothing_is_stored(make, fake, admin, user, sender_id):
    fake.updates = [written(sender_id, "¿cuánto me debe Bruno?")]

    make().poll_once(0)

    assert titles(admin, user) == []
    assert sent_texts(fake) == ["No tengo a nadie con ese nombre"]
