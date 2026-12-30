"""«Editar»: the question it asks and the reply that answers it, through the bot."""

from datetime import timedelta

import httpx
import pytest

from brain import answers, bot, callbacks, prompts, states
from brain.bot_api import BotApi, Unreachable
from brain.clock import FixedClock
from brain.db.session import as_user
from brain.telegram_channel import TelegramChannel
from conftest import connect
from fake_bot_api import FakeBotApi
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_messages import (  # noqa: F401  `admin` and the like are fixtures
    LATER,
    admin,
    conn,
    create,
    no_holidays,
    queue,
    user,
)  # fmt: skip

ANSWERED, GONE = "Esa pregunta ya está respondida", "Eso ya no aplica"
ASKED, CHANGED = prompts.hinted("Escribe el nuevo título de: Foco"), "Título cambiado: Foco nuevo"


class Chat:
    """One user's chat with the bot."""

    def __init__(self, fake, listener, sender_id):
        self.fake, self.listener, self.sender_id = fake, listener, sender_id
        self._updates = 0
        self.fails = False  # the next delivery's first send

    def _deliver(self, kind, body):
        self._updates += 1
        self.again({"update_id": self._updates, kind: body})

    def again(self, update=None):
        """Deliver an update; with none, the last one once more, as to a bot just started."""
        if update:
            self.last = update
        else:
            self.listener._handled.clear()
        self.fake.updates = [self.last]
        self.fake.calls.clear()
        if self.fails:
            self.fails = False
            served = {"ok": True, "result": [self.last]}
            self.fake.replies = [httpx.Response(200, json=served), httpx.Response(502)]
        self.listener.poll_once(self.last["update_id"])

    def tap(self, data):
        chat = {"id": self.sender_id, "type": "private"}
        message = {"message_id": 7, "date": int(LATER.timestamp()), "chat": chat}
        self._deliver("callback_query", {"id": "cb", "from": {"id": self.sender_id}, "message": message, "data": data})

    def write(self, text, to=None):
        """A message, as a reply to the message `to`."""
        chat = {"id": self.sender_id, "type": "private"}
        body = {"message_id": 100 + self._updates, "date": int(LATER.timestamp()), "chat": chat, "text": text}
        if to is not None:
            body["reply_to_message"] = {"message_id": int(to)}
        self._deliver("message", body | {"from": {"id": self.sender_id}})

    def said(self):
        return [params["text"] for method, params in self.fake.calls if method == "sendMessage"]


@pytest.fixture
def chat(database, sender_id):
    fake = FakeBotApi()
    with fake.client() as client:
        clock = FixedClock(LATER + timedelta(minutes=1))
        api = BotApi("123:invented-token", client)
        sender = TelegramChannel(api, lambda: connect(database, "app"), 10)
        config = bot.Config(long_poll_seconds=30, update_tries=3, send_timeout_seconds=10)
        listener = bot.Bot(
            api, lambda: connect(database, "app"), clock, sender, {}, config, bot.ChatHandlers(clock, {})
        )
        yield Chat(fake, listener, sender_id)
        listener.close()


def prompts_of(admin, user):
    query = "SELECT provider_message_id, used_at IS NOT NULL FROM bot_prompt WHERE user_id = %s ORDER BY created_at"
    return admin.execute(query, [user]).fetchall()


def titles(admin, user):
    query = "SELECT title FROM item WHERE user_id = %s ORDER BY created_at, title"
    return [title for (title,) in admin.execute(query, [user])]


@pytest.fixture
def asked(chat, conn, admin, user):
    """An item whose «Editar» was tapped: its id and the id of the question."""
    item_id = create(conn, user)
    chat.tap(callbacks.pack(callbacks.ASK_TITLE, item_id))
    assert chat.said() == [ASKED]
    [(question, _)] = prompts_of(admin, user)
    return item_id, question


def test_the_reply_changes_the_title_once_and_edits_the_reminder(chat, conn, admin, user, queue):
    item_id = create(conn, user)
    queue.send(queue.row(item_id))
    chat.tap(callbacks.pack(callbacks.ASK_TITLE, item_id))
    [(question, _)] = prompts_of(admin, user)

    chat.write("Foco nuevo", to=question)

    assert chat.said() == [CHANGED]
    assert [params["text"] for method, params in chat.fake.calls if method == "editMessageText"] == ["Foco nuevo"]
    assert (titles(admin, user), prompts_of(admin, user)) == (["Foco nuevo"], [(question, True)])
    updated = admin.execute("SELECT updated_at FROM item WHERE id = %s", [item_id]).fetchone()

    chat.again()

    assert chat.said() == [CHANGED]
    assert admin.execute("SELECT updated_at FROM item WHERE id = %s", [item_id]).fetchone() == updated

    chat.write("Otro", to=question)

    assert chat.said() == [ANSWERED]
    assert titles(admin, user) == ["Foco nuevo"]


def test_a_blank_answer_asks_again(chat, admin, user, asked):
    _, question = asked

    chat.write("   ", to=question)

    assert chat.said() == [f"No entendí. {ASKED}"]
    (first, second) = prompts_of(admin, user)
    assert (first, second[1], titles(admin, user)) == ((question, False), False, ["Foco"])

    chat.write("Foco nuevo", to=second[0])
    assert chat.said() == [CHANGED]


def test_a_plain_message_is_an_item_and_the_question_stays_open(chat, admin, user, asked):
    _, question = asked

    chat.write("comprar pan")
    assert titles(admin, user) == ["Foco", "comprar pan"]

    chat.write("Foco nuevo", to=question)
    assert chat.said() == [CHANGED]


def test_a_reply_to_any_other_message_is_captured(chat, admin, user, asked):
    chat.write("comprar pan", to=999)

    assert titles(admin, user) == ["Foco", "comprar pan"]


def test_an_item_dropped_since_is_gone_and_stays_so(chat, conn, admin, user, asked):
    item_id, question = asked
    states.drop(conn, user, item_id, LATER)

    chat.write("Foco nuevo", to=question)
    chat.again()

    assert chat.said() == [GONE]
    assert (titles(admin, user), prompts_of(admin, user)) == (["Foco"], [(question, False)])


def test_a_command_as_a_reply_shows_the_help(chat, admin, user, asked):
    chat.write("/x", to=asked[1])

    assert chat.said()[0].startswith("Escribe lo que quieras recordar")
    assert titles(admin, user) == ["Foco"]


def test_a_reply_whose_send_failed_arrives_with_one_edit(chat, admin, user, asked):
    item_id, question = asked

    chat.fails = True
    with pytest.raises(Unreachable):
        chat.write("Foco nuevo", to=question)
    updated = admin.execute("SELECT updated_at FROM item WHERE id = %s", [item_id]).fetchone()
    chat.again()

    assert chat.said() == [CHANGED]
    assert admin.execute("SELECT updated_at FROM item WHERE id = %s", [item_id]).fetchone() == updated


def test_a_refused_answer_whose_send_failed_is_refused_again(chat, admin, user, asked):
    _, question = asked

    chat.fails = True
    with pytest.raises(Unreachable):
        chat.write("   ", to=question)
    chat.again()

    assert chat.said() == [f"No entendí. {ASKED}"]
    assert titles(admin, user) == ["Foco"]


def test_a_very_long_title_still_gets_its_reply(chat, admin, user, asked):
    _, question = asked

    chat.write("a" * 10_000, to=question)

    [said] = chat.said()
    assert said.startswith("Título cambiado: aaa") and said.endswith("…") and len(said) < 4096
    assert titles(admin, user) == ["a" * 10_000]


NEW_QUESTIONS = [
    ("note", "view", "Escribe la nota de «Foco»"),
    ("date", "due", "¿Qué día? «Foco»"),
    ("new_name", "person_with", "¿Cómo se llama?"),
]


@pytest.mark.parametrize(("kind", "subject", "text"), NEW_QUESTIONS, ids=[kind for kind, _, _ in NEW_QUESTIONS])
def test_a_new_question_keeps_its_subject_when_asked_again(chat, conn, admin, user, kind, subject, text):
    item_id = create(conn, user)
    question = prompts.Question(kind, "?", item_id=item_id, subject=subject)
    chat.listener._ask(conn, user, chat.sender_id, question)
    [(sent, _)] = prompts_of(admin, user)

    with as_user(conn, user):
        prompt = prompts.find_in(conn, user, sent)
        assert (prompt.kind, prompt.item_id, prompt.subject) == (kind, item_id, subject)
        answer = answers._Answer(conn, user, LATER, chat.sender_id, "200", "", LATER, prompt)
        [asked_again] = answers._again(answer).asks

    assert (asked_again.kind, asked_again.item_id, asked_again.subject) == (kind, item_id, subject)
    assert asked_again.text == f"No entendí. {text}"


def test_a_refused_answer_keeps_the_subject_of_its_question(chat, conn, admin, user):
    item_id = create(conn, user)
    question = prompts.Question("title", "?", item_id=item_id, subject="view")
    chat.listener._ask(conn, user, chat.sender_id, question)
    [(sent, _)] = prompts_of(admin, user)

    chat.write("   ", to=sent)

    query = "SELECT subject FROM bot_prompt WHERE user_id = %s ORDER BY created_at"
    assert admin.execute(query, [user]).fetchall() == [("view",), ("view",)]


CANCELLED = "Cancelado"


def written_state(admin, user):
    """The rows an answer could change."""
    tables = ("item", "follow_up", "item_date", "user_setting", "ledger_entry")
    query = "SELECT * FROM {} WHERE user_id = %s"
    return {table: sorted(map(repr, admin.execute(query.format(table), [user]))) for table in tables}


def ask(chat, conn, admin, user, question):
    chat.listener._ask(conn, user, chat.sender_id, question)
    return prompts_of(admin, user)[-1][0]


@pytest.mark.parametrize("kind", list(answers._KINDS))
def test_cancelar_closes_a_question_of_any_kind(chat, conn, admin, user, kind):
    item_id = create(conn, user)
    question = ask(chat, conn, admin, user, prompts.Question(kind, "?", item_id=item_id))
    before = written_state(admin, user)

    chat.write("cancelar", to=question)

    assert chat.said() == [CANCELLED]
    assert prompts_of(admin, user) == [(question, True)]
    assert written_state(admin, user) == before


@pytest.mark.parametrize("word", ["cancelar", "Cancelar.", " ¡CANCELAR! "])
def test_a_cancelled_question_stays_used(chat, admin, user, asked, word):
    _, question = asked

    chat.write(word, to=question)
    chat.again()
    assert chat.said() == [CANCELLED]
    assert prompts_of(admin, user) == [(question, True)]

    chat.write("Foco nuevo", to=question)
    assert chat.said() == [ANSWERED]
    chat.write("cancelar", to=question)
    assert chat.said() == [ANSWERED]
    assert titles(admin, user) == ["Foco"]


def test_a_longer_text_that_starts_with_cancelar_is_the_answer(chat, admin, user, asked):
    chat.write("cancelar la suscripción", to=asked[1])

    assert titles(admin, user) == ["cancelar la suscripción"]


def test_cancelar_that_is_no_reply_is_an_item(chat, admin, user, asked):
    chat.write("cancelar")

    assert titles(admin, user) == ["Foco", "cancelar"]


def test_cancelar_to_the_date_for_every_line_snoozes_nothing(chat, conn, admin, user):
    create(conn, user)
    question = ask(chat, conn, admin, user, prompts.Question("snooze", "?"))
    before = written_state(admin, user)

    chat.write("cancelar", to=question)

    assert chat.said() == [CANCELLED]
    assert written_state(admin, user) == before


def test_cancelar_to_a_new_date_gives_the_reminder_its_buttons_back(chat, conn, admin, user, queue):
    item_id = create(conn, user)
    queue.send(queue.row(item_id))
    question = ask(chat, conn, admin, user, prompts.Question("reschedule", "?", item_id=item_id, seen=0))

    chat.write("cancelar", to=question)

    assert chat.said() == [CANCELLED]
    [edit] = [params for method, params in chat.fake.calls if method == "editMessageText"]
    assert edit["reply_markup"]["inline_keyboard"]
