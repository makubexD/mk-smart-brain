"""The bot end to end: what is typed, what `ticker` queues, what `sender` sends and what a tap does
(spec-telegram.md section 8, G1-G15; spec-accounts.md, A10 and A14).
"""

import logging
import uuid
from datetime import date, datetime, time, timedelta

import httpx
import psycopg
import pytest

from brain import availability, bot, callbacks, capture, replies, screen_text, sender, ticker
from brain.bot_api import BotApi, Unreachable
from brain.clock import FixedClock
from brain.db.session import as_user
from brain.telegram_channel import TelegramChannel
from conftest import connect
from fake_bot_api import FakeBotApi
from seed import SEEDS
from test_sender import TOKEN, database, settings, slept  # noqa: F401  fixtures
from test_ticker import LIMA, no_holidays  # noqa: F401  fixture

# Monday 2 March 2026, 10:00 in Lima.
MONDAY = datetime(2026, 3, 2, 10, tzinfo=LIMA)
# In every title and in the user's name: no log may hold it.
SECRET = "Secreto"
CHAT = 555_000_111
GONE, ALREADY = "Eso ya no aplica", "Ya estaba hecho"
NOT_SAVED = "No pude guardar ese mensaje. Vuelve a escribirlo."


@pytest.fixture(autouse=True)
def nothing_private_is_logged(caplog):
    psycopg_log = logging.getLogger("psycopg")
    level = psycopg_log.level
    # As the command line leaves it.
    psycopg_log.setLevel(logging.CRITICAL)
    caplog.set_level(logging.DEBUG)
    yield
    psycopg_log.setLevel(level)
    # Formatted, so that a traceback is read too.
    format_record = logging.Formatter().format
    logged = "\n".join(format_record(each) for when in ("setup", "call") for each in caplog.get_records(when))
    logged += caplog.text
    assert SECRET not in logged
    assert TOKEN not in logged


class World:
    """One user with a linked chat, the three processes and one clock."""

    def __init__(self, database, settings, fake, client):
        self.database, self.settings, self.fake = database, settings, fake
        self.clock = FixedClock(MONDAY)
        self.api = BotApi(TOKEN, client)
        self.chat = TelegramChannel(self.api, lambda: connect(database, "app"), 10)
        self.admin = psycopg.connect(database, autocommit=True)
        self.user = uuid.uuid4()
        self.down = False  # whether the database can be reached
        self.bots = []
        self._updates = 0
        self._add_user()
        self.listener = self.start()

    def _add_user(self):
        SEEDS["app_user"](self.admin, self.user)
        self.admin.execute("UPDATE app_user SET display_name = %s WHERE id = %s", [SECRET, self.user])
        self.admin.execute(
            "INSERT INTO user_identity (user_id, channel, external_id, linked_at) VALUES (%s, 'telegram', %s, %s)",
            [self.user, str(CHAT), MONDAY],
        )
        with connect(self.database, "app") as conn, as_user(conn, self.user):
            availability.seed_week_in(conn, self.user, MONDAY)

    def start(self):
        """A `bot` process, as after a restart."""

        def open_conn():
            if self.down:
                raise psycopg.OperationalError("down")
            return connect(self.database, "app")

        config = bot.Config(long_poll_seconds=30, update_tries=3, send_timeout_seconds=10)
        made = bot.Bot(self.api, open_conn, self.clock, self.chat, {}, config, bot.ChatHandlers(self.clock, {}))
        self.bots.append(made)
        return made

    def close(self):
        for made in self.bots:
            made.close()
        self.admin.close()

    def rows(self, query, params=None):
        return self.admin.execute(query, params).fetchall()

    # What the user does.

    def typed(self, text, sender_id=CHAT, chat_type="private", to=None):
        """A message update, not yet handled. With `to`, a reply to that message."""
        self._updates += 1
        body = {
            "message_id": 1000 + self._updates,
            "date": int(self.clock.now().timestamp()),
            "from": {"id": sender_id},
            "chat": {"id": sender_id, "type": chat_type},
            "text": text,
        }
        if to is not None:
            body["reply_to_message"] = {"message_id": to}
        return {"update_id": self._updates, "message": body}

    def tapped(self, data, message_id, shown=None, sender_id=CHAT, replied=None):
        self._updates += 1
        chat = {"id": sender_id, "type": "private"}
        message = {"message_id": message_id, "date": int(self.clock.now().timestamp()), "chat": chat}
        if shown:
            message["reply_markup"] = {"inline_keyboard": shown}
        if replied:
            message["reply_to_message"] = replied
        callback = {"id": f"cb{self._updates}", "from": {"id": sender_id}, "message": message, "data": data}
        return {"update_id": self._updates, "callback_query": callback}

    def poll(self, *updates, listener=None):
        """The calls that one poll made, `getUpdates` left out."""
        self.fake.updates = list(updates)
        before = len(self.fake.calls)
        (listener or self.listener).poll_once(0)
        return [call for call in self.fake.calls[before:] if call[0] != "getUpdates"]

    def write(self, text, to=None):
        return self.poll(self.typed(text, to=to))

    def tap(self, data, message_id, shown=None, replied=None):
        """The toast of a tap and the calls it made."""
        calls = self.poll(self.tapped(data, message_id, shown, replied=replied))
        [answer] = [params for method, params in calls if method == "answerCallbackQuery"]
        return answer.get("text"), calls

    # What the machine does.

    def run_at(self, instant):
        """A pass of `ticker` and one of `sender`; the messages sent, each with the chat's id of it."""
        self.clock.set(instant)
        with connect(self.database, "ticker") as ticking:
            ticker.tick(ticking, self.clock, {})
        before = len(self.fake.calls)
        sender.run(self.settings, self.chat, self.clock, {}, once=True)
        sent = [params for method, params in self.fake.calls[before:] if method == "sendMessage"]
        query = "SELECT provider_message_id FROM sent_message WHERE user_id = %s ORDER BY provider_message_id::bigint"
        ids = [int(each) for (each,) in self.rows(query, [self.user])]
        return list(zip(ids[len(ids) - len(sent) :], sent, strict=True))

    def remind(self):
        """Run at the next instant a reminder is due, and give back the message it sent."""
        [(due,)] = self.rows("SELECT min(next_fire_at) FROM follow_up WHERE user_id = %s", [self.user])
        [message] = self.run_at(due)
        return message

    def buttons_sent(self):
        """The data of every button of every call."""
        return [
            each["callback_data"]
            for _, params in self.fake.calls
            for row in params.get("reply_markup", {}).get("inline_keyboard", [])
            for each in row
            if "callback_data" in each
        ]

    def question(self):
        """The chat's id of the last question the bot asked."""
        query = "SELECT provider_message_id FROM bot_prompt WHERE user_id = %s AND kind <> 'handled'"
        [(message_id,)] = self.rows(f"{query} ORDER BY created_at DESC LIMIT 1", [self.user])
        return int(message_id)

    # What is stored.

    def state_of(self, title):
        """The state, the note and whether it is snoozed."""
        query = (
            "SELECT i.state, i.note, f.paused_until IS NOT NULL FROM item AS i"
            " JOIN follow_up AS f ON f.user_id = i.user_id AND f.item_id = i.id WHERE i.user_id = %s AND i.title = %s"
        )
        [row] = self.rows(query, [self.user, title])
        return row

    def items(self):
        return [state for (state,) in self.rows("SELECT state FROM item WHERE user_id = %s", [self.user])]

    def completions(self):
        """(day, whether it stands) in the order of the days."""
        query = "SELECT done_on, undone_at IS NULL FROM completion WHERE user_id = %s ORDER BY done_on, undone_at"
        return self.rows(query, [self.user])


@pytest.fixture
def world(database, settings, slept):
    fake = FakeBotApi()
    with fake.client() as client:
        made = World(database, settings, fake, client)
        yield made
        made.close()


def keyboard_of(params):
    return params["reply_markup"]["inline_keyboard"]


def button(keyboard, text):
    [found] = [each for row in keyboard for each in row if each["text"].startswith(text)]
    return found["callback_data"]


def edited(calls):
    """The buttons the tapped message was given."""
    [params] = [params for method, params in calls if method.startswith("editMessage")]
    return keyboard_of(params)


def sent_texts(calls):
    return [params["text"] for method, params in calls if method == "sendMessage"]


def test_g1_the_same_message_update_twice_is_one_item_and_one_reply(world):
    update = world.typed(f"comprar {SECRET}")

    calls = world.poll(update) + world.poll(update)

    assert world.items() == ["open"]
    assert sent_texts(calls) == [f"Guardado: comprar {SECRET}"]


def test_g2_done_twice_then_undo_then_done(world):
    world.write(f"comprar {SECRET} mañana")
    message_id, reminder = world.remind()
    done = button(keyboard_of(reminder), "✓")

    _, calls = world.tap(done, message_id)
    again, _ = world.tap(done, message_id)

    assert again == ALREADY
    assert [stands for _, stands in world.completions()] == [True]

    _, undone = world.tap(button(edited(calls), "Deshacer"), message_id)
    assert world.items() == ["open"]

    world.tap(button(edited(undone), "✓"), message_id)

    assert world.items() == ["done"]
    assert sorted(stands for _, stands in world.completions()) == [False, True]


def test_g3_an_old_done_button_on_a_repeating_item_leaves_the_next_time_open(world):
    world.write(f"regar {SECRET} cada día")
    message_id, reminder = world.remind()
    done = button(keyboard_of(reminder), "✓")
    world.tap(done, message_id)

    toast, _ = world.tap(done, message_id)

    assert toast == ALREADY
    assert world.items() == ["open"]
    assert len(world.completions()) == 1


def test_g4_a_crash_before_the_update_is_confirmed_has_one_effect(world):
    update = world.typed(f"comprar {SECRET}")
    world.fake.updates = [update]
    # The item is saved and the reply never leaves.
    served = httpx.Response(200, json={"ok": True, "result": [update]})
    world.fake.replies = [served, httpx.ConnectError("lost")]
    with pytest.raises(Unreachable):
        world.listener.poll_once(0)

    calls = world.poll(update, listener=world.start())

    assert world.items() == ["open"]
    assert sent_texts(calls) == [f"Guardado: comprar {SECRET}"]


def test_g5_an_update_that_always_fails_is_told_and_later_ones_are_handled(world, monkeypatch):
    kept = capture.capture

    def fails(conn, user_id, at, text, *args, **kwargs):
        if text.startswith("rompe"):
            raise RuntimeError(text)
        return kept(conn, user_id, at, text, *args, **kwargs)

    monkeypatch.setattr(capture, "capture", fails)
    broken, fine = world.typed(f"rompe {SECRET}"), world.typed(f"comprar {SECRET}")

    calls = [call for _ in range(3) for call in world.poll(broken, fine)]

    assert sent_texts(calls) == [NOT_SAVED, f"Guardado: comprar {SECRET}"]
    assert world.items() == ["open"]


@pytest.mark.parametrize("who", ["stranger", "group", "disabled user"])
def test_g6_a_stranger_a_group_or_a_disabled_user_gets_nothing(world, who):
    extra = {"stranger": {"sender_id": 999}, "group": {"chat_type": "group"}, "disabled user": {}}[who]
    if who == "disabled user":
        world.admin.execute("UPDATE app_user SET status = 'disabled' WHERE id = %s", [world.user])

    assert world.poll(world.typed(f"comprar {SECRET}", **extra)) == []
    assert world.items() == []


def item_of(world, title):
    [(item_id,)] = world.rows("SELECT id FROM item WHERE user_id = %s AND title = %s", [world.user, title])
    return item_id


def of_item(keyboard, code, item_id):
    """The data of the one button of `code` for the item: found by its id, whatever its label says."""
    found = []
    for row in keyboard:
        for each in row:
            tapped, parts = callbacks.unpack(each.get("callback_data", ""))
            if tapped == code and callbacks.to_id(parts[0]) == item_id:
                found.append(each["callback_data"])
    [data] = found
    return data


def test_g8_every_button_fits_in_64_bytes(world):
    world.write(f"comprar {SECRET} mañana")
    calls = world.write(f"Ana me debe 50 soles de {SECRET} mañana")
    [reply] = [params for method, params in calls if method == "sendMessage"]
    world.tap(button(keyboard_of(reply), "Confirmar"), 1)
    world.write(f"regar {SECRET} cada día")
    [(due,)] = world.rows("SELECT max(next_fire_at) FROM follow_up WHERE user_id = %s", [world.user])
    [(message_id, reminder)] = world.run_at(due)
    shown = keyboard_of(reminder)
    world.tap(button(shown, "Posponer todo"), message_id, shown)
    world.tap(of_item(shown, callbacks.MORE, item_of(world, f"regar {SECRET}")), message_id, shown)
    _, done = world.tap(of_item(shown, callbacks.DONE, item_of(world, f"comprar {SECRET}")), message_id, shown)
    world.tap(button(edited(done), "Deshacer"), message_id)

    next_day = due.astimezone(LIMA).date() + timedelta(days=1)
    [(check_id, check)] = world.run_at(datetime.combine(next_day, time(9), LIMA))
    shown = keyboard_of(check)
    world.tap(button(shown, "☐ Ana"), check_id, shown)
    _, ticked = world.tap(button(shown, f"☐ regar {SECRET}"), check_id, shown)
    # The tick also redraws the reminder; the check only has its buttons changed.
    [again] = [keyboard_of(params) for method, params in ticked if method == "editMessageReplyMarkup"]
    world.tap(button(again, "Deshacer"), check_id, again)

    data = world.buttons_sent()
    # The codes that carry two ids are the long ones.
    long_codes = {callbacks.UNDO_DONE, callbacks.TICK, callbacks.UNDO_TICK}
    assert long_codes <= {callbacks.unpack(each)[0] for each in data}
    money_from_a_tick = [
        each
        for each in data
        if callbacks.unpack(each)[0] == callbacks.DONE_PAID and len(callbacks.unpack(each)[1]) == 4
    ]
    assert money_from_a_tick
    assert max(len(each.encode()) for each in data) <= 64


def test_g8_every_button_of_questions_and_swipes_fits_in_64_bytes(world):
    # Alone, so that its reminder is not grouped. The third snooze asks keep or drop, with «Otra fecha».
    world.write(f"regar {SECRET} mañana")
    message_id, _ = world.remind()
    for day in ("12 marzo", "13 marzo", "14 marzo"):
        world.write(day, to=message_id)
    [trip] = [params for method, params in world.write("viajo el 10") if method == "sendMessage"]
    [money] = [params for method, params in world.write(f"Ana me debe 50 soles de {SECRET}") if method == "sendMessage"]
    world.tap(button(keyboard_of(money), "Cambiar moneda"), 1)
    world.write(f"comprar {SECRET} mañana")
    world.write(f"vender {SECRET} mañana")
    message_id, reminder = world.remind()
    world.tap(button(keyboard_of(reminder), "Posponer todo"), message_id)
    world.tap(of_item(keyboard_of(reminder), callbacks.MORE, item_of(world, f"comprar {SECRET}")), message_id)
    [asked] = [params for method, params in world.write(f"nota {SECRET}", to=message_id) if method == "sendMessage"]
    replied = {"message_id": 1, "date": int(world.clock.now().timestamp()), "text": f"nota {SECRET}"}
    world.tap(button(keyboard_of(asked), f"comprar {SECRET}"), 2, replied=replied)

    data = world.buttons_sent()
    codes = {callbacks.unpack(each)[0] for each in data}
    assert {
        callbacks.ASK_TITLE, callbacks.ASK_SNOOZE_DATE, callbacks.ASK_SNOOZE_ALL_DATE, callbacks.ASK_NEW_DATE,
        callbacks.ASK_PART, callbacks.REDRAW_REPLY, callbacks.PICK_ITEM, callbacks.UNDO_NOTE,
    } <= codes  # fmt: skip
    assert max(len(each.encode()) for each in data) <= 64


def test_g7_a_message_that_is_no_reply_is_captured_and_the_question_still_waits(world):
    world.write(f"comprar {SECRET} mañana")
    message_id, reminder = world.remind()
    _, calls = world.tap(button(keyboard_of(reminder), "Más"), message_id)
    world.tap(button(edited(calls), "Editar"), message_id)
    question = world.question()

    calls = world.write(f"vender {SECRET}")

    assert sent_texts(calls) == [f"Guardado: vender {SECRET}"]
    calls = world.write(f"pintar {SECRET}", to=question)
    assert sent_texts(calls) == [f"Título cambiado: pintar {SECRET}"]
    assert world.state_of(f"pintar {SECRET}")[0] == "open"


@pytest.mark.parametrize(
    ("text", "after", "undone"),
    [
        ("listo", ("done", None, False), "Deshecho"),
        ("mañana", ("open", None, True), "Deshecho"),
        (f"traer {SECRET}", ("open", f"traer {SECRET}", False), "Quitado de la nota"),
    ],
    ids=["done", "date", "note"],
)
def test_g14_a_reply_to_a_reminder_acts_and_can_be_undone(world, text, after, undone):
    title = f"comprar {SECRET}"
    world.write(f"{title} mañana")
    message_id, _ = world.remind()

    calls = world.write(text, to=message_id)

    assert world.state_of(title) == after
    [said] = [params for method, params in calls if method == "sendMessage"]
    toast, _ = world.tap(button(keyboard_of(said), "Deshacer"), 1)
    assert toast == undone
    state, note, snoozed = world.state_of(title)
    assert (state, note or None, snoozed) == ("open", None, False)


def test_g15_a_reply_to_a_grouped_reminder_asks_which_and_changes_that_one(world):
    world.write(f"comprar {SECRET} mañana")
    world.write(f"vender {SECRET} mañana")
    message_id, _ = world.remind()
    update = world.typed("listo", to=message_id)

    [asked] = [params for method, params in world.poll(update) if method == "sendMessage"]

    assert asked["text"] == "¿Para cuál?"
    assert world.items() == ["open", "open"]
    replied = {key: update["message"][key] for key in ("message_id", "date", "text")}
    world.tap(button(keyboard_of(asked), f"vender {SECRET}"), 1, replied=replied)
    assert world.state_of(f"comprar {SECRET}")[0] == "open"
    assert world.state_of(f"vender {SECRET}")[0] == "done"


def test_other_date_on_an_old_keep_or_drop_leaves_the_next_occurrence(world):
    world.write(f"regar {SECRET} cada semana")
    message_id, _ = world.remind()
    for day in ("12 marzo", "13 marzo"):
        world.write(day, to=message_id)
    calls = world.write("14 marzo", to=message_id)
    [asked] = [params for method, params in calls if method == "sendMessage" and "Sigue" in params["text"]]
    sent_at = world.clock.now()
    world.clock.advance(timedelta(days=1))
    world.write("listo", to=message_id)
    update = world.tapped(button(keyboard_of(asked), "Otra fecha"), 5000)
    update["callback_query"]["message"]["date"] = int(sent_at.timestamp())

    calls = world.poll(update)

    assert sent_texts(calls) == []
    [answer] = [params for method, params in calls if method == "answerCallbackQuery"]
    assert answer["text"] == ALREADY


def test_g9_a_tap_on_a_dropped_item_says_so_and_changes_nothing(world):
    world.write(f"comprar {SECRET} mañana")
    message_id, reminder = world.remind()
    shown = keyboard_of(reminder)
    _, calls = world.tap(button(shown, "Más"), message_id)
    world.tap(button(edited(calls), "Dejar"), message_id)

    toast, _ = world.tap(button(shown, "✓"), message_id)

    assert toast == GONE
    assert world.items() == ["dropped"]
    assert world.completions() == []


def test_g10_a_message_from_a_blocked_identity_clears_the_block(world):
    world.admin.execute("UPDATE user_identity SET blocked_at = %s WHERE user_id = %s", [MONDAY, world.user])

    world.write(f"comprar {SECRET}")

    assert world.rows("SELECT blocked_at FROM user_identity WHERE user_id = %s", [world.user]) == [(None,)]


def morning_check(world):
    """A daily item reminded and left open: the check of the next morning, and that day."""
    world.write(f"regar {SECRET} cada día")
    world.remind()
    [(due,)] = world.rows("SELECT max(scheduled_for) FROM outbox WHERE user_id = %s", [world.user])
    today = due.astimezone(LIMA).date() + timedelta(days=1)
    [check] = world.run_at(datetime.combine(today, time(9), LIMA))
    return check, today


def days_done(world):
    return [day for day, stands in world.completions() if stands]


def both_days(today: date):
    return [today - timedelta(days=1), today]


def test_g11_a_morning_tick_then_todays_done_close_two_days(world):
    (check_id, check), today = morning_check(world)
    shown = keyboard_of(check)
    world.tap(button(shown, "☐"), check_id, shown)
    message_id, reminder = world.remind()

    toast, _ = world.tap(button(keyboard_of(reminder), "✓"), message_id)

    assert toast is None
    assert days_done(world) == both_days(today)


def test_g12_todays_done_then_the_morning_tick_close_two_days(world):
    (check_id, check), today = morning_check(world)
    message_id, reminder = world.remind()
    world.tap(button(keyboard_of(reminder), "✓"), message_id)
    shown = keyboard_of(check)

    toast, _ = world.tap(button(shown, "☐"), check_id, shown)

    assert toast is None
    assert days_done(world) == both_days(today)


def test_g13_a_database_down_for_10_minutes_loses_and_repeats_nothing(world):
    updates = [world.typed(f"comprar {SECRET}"), world.typed(f"vender {SECRET}")]
    world.fake.updates = updates
    world.down = True
    for _ in range(10):
        with pytest.raises(psycopg.OperationalError):
            world.listener.poll_once(0)
        world.clock.advance(timedelta(minutes=1))
    assert world.fake.calls == []  # nothing was asked for, so nothing was confirmed

    world.down = False
    calls = world.poll(*updates)

    assert sent_texts(calls) == [f"Guardado: comprar {SECRET}", f"Guardado: vender {SECRET}"]
    assert world.items() == ["open", "open"]


def test_undoing_a_payment_from_its_notice_shows_it(world):
    world.admin.execute("INSERT INTO person (id, user_id, name) VALUES (%s, %s, 'Ana')", [uuid.uuid4(), world.user])
    [reply] = [params for method, params in world.write("le debo 500 soles a Ana") if method == "sendMessage"]
    world.tap(button(keyboard_of(reply), "Confirmar"), 1)
    [reply] = [params for method, params in world.write("le pagué 500 a Ana") if method == "sendMessage"]
    confirm = keyboard_of(reply)[0][0]["callback_data"]
    _, calls = world.tap(confirm, 2)
    [notice] = [params for method, params in calls if method == "sendMessage"]

    toast, calls = world.tap(button(keyboard_of(notice), "Deshacer"), 3)

    assert toast == "Deshecho"
    assert edited(calls) == []
    assert world.items() == ["open"]


def test_the_drop_question_loses_its_buttons_once_answered(world):
    world.write(f"comprar {SECRET} mañana")
    message_id, reminder = world.remind()
    drop_of_a_question = callbacks.pack(
        callbacks.DROP, callbacks.to_id(callbacks.unpack(button(keyboard_of(reminder), "✓"))[1][0])
    )

    _, calls = world.tap(drop_of_a_question, message_id + 1000)

    [buttons] = [params for method, params in calls if method == "editMessageReplyMarkup"]
    assert keyboard_of(buttons) == []
    assert world.items() == ["dropped"]


def test_posponer_todo_has_a_way_back(world):
    world.write(f"comprar {SECRET} mañana")
    world.write(f"vender {SECRET} mañana")
    message_id, reminder = world.remind()
    _, calls = world.tap(button(keyboard_of(reminder), "Posponer todo"), message_id)

    _, calls = world.tap(button(edited(calls), "Volver"), message_id)

    assert edited(calls) == keyboard_of(reminder)


@pytest.mark.parametrize(
    ("text", "said", "items"),
    [(f"comprar {SECRET}", "Guardado", ["open"]), ("hoy no trabajo", NOT_SAVED, [])],
)
def test_a_reply_that_cannot_be_written_says_saved_only_for_an_item(world, monkeypatch, text, said, items):
    def fails(*args):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(replies, "reply", fails)
    update = world.typed(text)

    calls = [call for _ in range(3) for call in world.poll(update)]

    assert sent_texts(calls) == [said]
    assert world.items() == items


def test_a10_an_unknown_sender_gets_no_reply_and_stores_nothing(world):
    stranger = [world.typed(f"comprar {SECRET}", sender_id=999), world.tapped("b", 1, sender_id=999)]

    assert world.poll(*stranger) == []
    assert world.items() == []


def test_a14_the_same_update_after_a_restart_has_one_effect(world):
    update = world.typed(f"comprar {SECRET}")

    world.poll(update)
    world.poll(update, listener=world.start())

    assert world.items() == ["open"]


BOTTOM = {
    "keyboard": [[{"text": "Hoy"}, {"text": "Pendientes"}, {"text": "Dinero"}, {"text": "Ajustes"}]],
    "is_persistent": True,
    "resize_keyboard": True,
}


def sent(calls: list) -> list[dict]:
    return [params for method, params in calls if method == "sendMessage"]


@pytest.mark.parametrize(
    "word, title", [("Hoy", "Hoy"), (" Pendientes ", "Pendientes"), ("Dinero", "Dinero"), ("Ajustes", "Ajustes")]
)
def test_g16_a_bottom_word_typed_alone_opens_its_screen_and_stores_nothing(world: World, word: str, title: str) -> None:
    [params] = sent(world.write(word))

    assert params["text"].split("\n")[0] == title
    assert world.items() == []


def test_g16_a_bottom_word_in_lower_case_is_captured(world: World) -> None:
    world.write("hoy")

    assert world.items() == ["open"]


def test_g16_a_reply_to_a_list_is_captured(world: World) -> None:
    world.write("/hoy")

    world.write("comprar pan", to=1)

    assert world.items() == ["open"]


def test_g16_hoy_replied_to_a_date_question_answers_it(world: World) -> None:
    world.write("pagar la luz")
    [(item_id,)] = world.rows("SELECT id FROM item")
    world.tap(callbacks.pack(callbacks.ASK_NEW_DATE, item_id, 0), 1)

    [params] = sent(world.write("Hoy", to=world.question()))

    assert params["text"].startswith("Nueva fecha")
    assert world.items() == ["open"]


@pytest.mark.parametrize("command", ["/start", "/ayuda", "/x"])
def test_the_help_lists_every_command_over_the_bottom_buttons(world: World, command: str) -> None:
    [params] = sent(world.write(command))

    assert params["text"].startswith("Escribe lo que quieras recordar")
    assert all(f"/{name} — " in params["text"] for name in screen_text.COMMANDS)
    assert params["reply_markup"] == BOTTOM


def test_every_command_of_the_menu_has_a_screen(world: World) -> None:
    for name in screen_text.COMMANDS:
        [params] = sent(world.write(f"/{name}"))
        assert params["text"].startswith("Escribe lo que") == (name == "ayuda"), name


def test_only_a_screen_with_no_buttons_carries_the_bottom_ones(world: World) -> None:
    [with_buttons] = sent(world.write("/pendientes"))
    [without] = sent(world.write("/hoy"))
    [saved] = sent(world.write("comprar pan"))

    assert "inline_keyboard" in with_buttons["reply_markup"]
    assert without["reply_markup"] == BOTTOM
    assert "keyboard" not in saved.get("reply_markup", {})
