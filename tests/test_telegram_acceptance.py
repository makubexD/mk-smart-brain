"""The bot end to end: what is typed, what `ticker` queues, what `sender` sends and what a tap does
(spec-telegram.md section 8, G1-G13; spec-accounts.md, A10 and A14).
"""

import logging
import uuid
from datetime import date, datetime, time, timedelta

import httpx
import psycopg
import pytest

from brain import availability, bot, callbacks, capture, replies, sender, ticker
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
        made = bot.Bot(self.api, open_conn, self.clock, self.chat, {}, config, bot.ChatHandlers(self.clock))
        self.bots.append(made)
        return made

    def close(self):
        for made in self.bots:
            made.close()
        self.admin.close()

    def rows(self, query, params=None):
        return self.admin.execute(query, params).fetchall()

    # What the user does.

    def typed(self, text, sender_id=CHAT, chat_type="private"):
        """A message update, not yet handled."""
        self._updates += 1
        body = {
            "message_id": 1000 + self._updates,
            "date": int(self.clock.now().timestamp()),
            "from": {"id": sender_id},
            "chat": {"id": sender_id, "type": chat_type},
            "text": text,
        }
        return {"update_id": self._updates, "message": body}

    def tapped(self, data, message_id, shown=None, sender_id=CHAT):
        self._updates += 1
        message = {"message_id": message_id, "chat": {"id": sender_id, "type": "private"}}
        if shown:
            message["reply_markup"] = {"inline_keyboard": shown}
        callback = {"id": f"cb{self._updates}", "from": {"id": sender_id}, "message": message, "data": data}
        return {"update_id": self._updates, "callback_query": callback}

    def poll(self, *updates, listener=None):
        """The calls that one poll made, `getUpdates` left out."""
        self.fake.updates = list(updates)
        before = len(self.fake.calls)
        (listener or self.listener).poll_once(0)
        return [call for call in self.fake.calls[before:] if call[0] != "getUpdates"]

    def write(self, text):
        return self.poll(self.typed(text))

    def tap(self, data, message_id, shown=None):
        """The toast of a tap and the calls it made."""
        calls = self.poll(self.tapped(data, message_id, shown))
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

    # What is stored.

    def items(self):
        return [state for (state,) in self.rows("SELECT state FROM item WHERE user_id = %s", [self.user])]

    def completions(self):
        """(day, whether it stands) in the order of the days."""
        query = "SELECT done_on, undone_at IS NULL FROM completion WHERE user_id = %s ORDER BY done_on, undone_at"
        return self.rows(query, [self.user])


@pytest.fixture
def world(database, settings, slept):  # noqa: F811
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
    world.tap(button(shown, f"⏰ regar {SECRET}"), message_id, shown)
    _, done = world.tap(button(shown, f"✓ comprar {SECRET}"), message_id, shown)
    world.tap(button(edited(done), "Deshacer"), message_id)

    next_day = due.astimezone(LIMA).date() + timedelta(days=1)
    [(check_id, check)] = world.run_at(datetime.combine(next_day, time(9), LIMA))
    shown = keyboard_of(check)
    world.tap(button(shown, "☐ Ana"), check_id, shown)
    _, ticked = world.tap(button(shown, f"☐ regar {SECRET}"), check_id, shown)
    # The tick also redraws the reminder; the check only has its buttons changed.
    [again] = [keyboard_of(params) for method, params in ticked if method == "editMessageReplyMarkup"]
    world.tap(button(again, "Deshacer"), check_id, again)

    data = [
        each["callback_data"]
        for _, params in world.fake.calls
        for row in params.get("reply_markup", {}).get("inline_keyboard", [])
        for each in row
        if "callback_data" in each
    ]
    # The codes that carry two ids are the long ones.
    long_codes = {callbacks.UNDO_DONE, callbacks.TICK, callbacks.UNDO_TICK}
    assert long_codes <= {callbacks.unpack(each)[0] for each in data}
    money_from_a_tick = [
        each for each in data if callbacks.unpack(each)[0] == callbacks.DONE_PAID and len(callbacks.unpack(each)[1]) == 3
    ]
    assert money_from_a_tick
    assert max(len(each.encode()) for each in data) <= 64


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
    drop_of_a_question = callbacks.pack(callbacks.DROP, callbacks.to_id(callbacks.unpack(
        button(keyboard_of(reminder), "✓"))[1][0]))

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
