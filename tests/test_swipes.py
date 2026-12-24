"""A swipe-reply to a reminder with a done word or a date, through the bot."""

from datetime import timedelta

import pytest

from brain import callbacks, follow_up, ledger, states
from brain.bot_api import Unreachable
from brain.db.session import as_user
from test_answers import chat, prompts_of  # noqa: F401  fixture
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_line_facts import check_row
from test_messages import (  # noqa: F401  `admin` and the like are fixtures
    LATER, MON, NOW, admin, conn, create, no_holidays, queue, repeating, user,
)  # fmt: skip
from test_tap_done import ALREADY, GONE, completions, money, state

SUNDAY = MON - timedelta(days=1)
REMINDER = 7
DONE = "✓ Hecho"


@pytest.fixture
def remind(admin, user, queue):
    """One reminder of the item, sent as the message `REMINDER`."""

    def remind(item_id):
        sent = queue.send(queue.row(item_id))
        admin.execute("UPDATE sent_message SET provider_message_id = %s WHERE id = %s", [str(REMINDER), sent])

    return remind


def buttons(chat):
    """Of the last message sent with any."""
    sent = [params for method, params in chat.fake.calls if method == "sendMessage" and params.get("reply_markup")]
    return [button for row in sent[-1]["reply_markup"]["inline_keyboard"] for button in row] if sent else []


def paused(admin, item_id):
    return admin.execute("SELECT paused_until FROM follow_up WHERE item_id = %s", [item_id]).fetchone()[0]


def titles(admin, user):
    query = "SELECT title FROM item WHERE user_id = %s ORDER BY created_at, title"
    return [title for (title,) in admin.execute(query, [user])]


def done_days(admin, item_id):
    query = "SELECT done_on FROM completion WHERE item_id = %s AND undone_at IS NULL ORDER BY done_on"
    return [day for (day,) in admin.execute(query, [item_id])]


def test_a_done_word_closes_and_can_be_undone(chat, conn, admin, user, remind):
    item_id = create(conn, user)
    remind(item_id)

    chat.write("listo", to=REMINDER)

    assert chat.said() == [DONE]
    assert state(admin, item_id) == "done"
    [undo] = buttons(chat)
    chat.tap(undo["callback_data"])
    assert (undo["text"], state(admin, item_id)) == ("Deshacer", "open")
    chat.write("listo", to=REMINDER)
    assert (chat.said(), state(admin, item_id)) == ([DONE], "done")


@pytest.mark.parametrize("make", [create, repeating], ids=["once", "repeating"])
def test_the_same_update_again_closes_nothing_more(chat, conn, admin, user, remind, make):
    item_id = make(conn, user)
    remind(item_id)
    chat.write("listo", to=REMINDER)

    chat.again()

    assert chat.said() == [DONE]
    assert completions(admin, item_id) == (1, 1)


def test_an_old_reminder_leaves_the_next_occurrence_open(chat, conn, admin, user, remind):
    item_id = repeating(conn, user)
    remind(item_id)
    states.done(conn, user, item_id, "other:1", LATER)

    chat.write("listo", to=REMINDER)
    assert chat.said() == [ALREADY]
    chat.write("mañana", to=REMINDER)

    assert chat.said() == [ALREADY]
    assert (completions(admin, item_id), paused(admin, item_id)) == ((1, 1), None)


def test_a_tick_of_yesterday_does_not_block_today(chat, conn, admin, user, remind):
    item_id = create(conn, user, on=SUNDAY)
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "day")
    states.done(conn, user, item_id, "tg:tick:test", LATER, SUNDAY)
    remind(item_id)

    chat.write("listo", to=REMINDER)

    assert done_days(admin, item_id) == [SUNDAY, MON]


def test_a_date_snoozes_and_can_be_undone(chat, conn, admin, user, remind):
    item_id = create(conn, user)
    remind(item_id)

    chat.write("mañana", to=REMINDER)

    assert chat.said() == ["Pospuesto para mar 3 mar"]
    assert paused(admin, item_id) is not None
    chat.again()
    assert chat.said() == ["Pospuesto para mar 3 mar"]
    revision = admin.execute("SELECT snooze_revision FROM follow_up WHERE item_id = %s", [item_id]).fetchone()
    assert revision == (1,)
    [undo] = buttons(chat)
    chat.tap(undo["callback_data"])
    assert paused(admin, item_id) is None


def test_today_asks_for_another_day(chat, conn, admin, user, remind):
    item_id = create(conn, user)
    remind(item_id)

    chat.write("hoy", to=REMINDER)

    assert chat.said() == ["¿Para qué día? Foco"]
    assert paused(admin, item_id) is None
    chat.write("mañana", to=prompts_of(admin, user)[-1][0])
    assert paused(admin, item_id) is not None


@pytest.mark.parametrize("text", ["listo", "mañana"])
def test_a_reminder_of_a_skipped_occurrence_is_gone(chat, conn, admin, user, remind, text):
    item_id = repeating(conn, user)
    remind(item_id)
    with as_user(conn, user):
        day = admin.execute("SELECT first_day FROM item_date WHERE item_id = %s", [item_id]).fetchone()[0]
    assert follow_up.skip_once(conn, user, item_id, LATER, day)

    chat.write(text, to=REMINDER)

    assert chat.said() == [GONE]
    assert (completions(admin, item_id), paused(admin, item_id)) == ((0, 0), None)


@pytest.mark.parametrize("text", ["listo", "mañana"])
def test_a_dropped_item_is_gone(chat, conn, admin, user, remind, text):
    item_id = create(conn, user)
    remind(item_id)
    states.drop(conn, user, item_id, LATER)

    chat.write(text, to=REMINDER)

    assert chat.said() == [GONE]


def test_a_balance_is_asked_about(chat, conn, admin, user, remind):
    item_id = money(conn, user, "owe")
    remind(item_id)

    chat.write("listo", to=REMINDER)

    assert chat.said() == ["Queda un saldo de 50 soles. ¿Qué pasó?"]
    assert state(admin, item_id) == "open"


def test_a_bill_asks_the_amount(chat, conn, admin, user, remind):
    item_id = repeating(conn, user)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    remind(item_id)

    chat.write("listo", to=REMINDER)

    assert chat.said() == ["¿Cuánto fue? Foco"]
    assert completions(admin, item_id) == (0, 0)


def test_other_words_are_captured(chat, conn, admin, user, remind):
    remind(create(conn, user))

    chat.write("comprar pan", to=REMINDER)

    assert "comprar pan" in [title.lower() for title in titles(admin, user)]


@pytest.mark.parametrize("to", ["check", "none"])
def test_a_reply_to_what_is_no_reminder_is_captured(chat, conn, admin, user, queue, to):
    item_id = create(conn, user)
    if to == "check":
        sent = queue.send(check_row(admin, user))
        admin.execute("UPDATE sent_message SET provider_message_id = %s WHERE id = %s", [str(REMINDER), sent])

    chat.write("listo", to=REMINDER)

    assert state(admin, item_id) == "open"
    assert len(titles(admin, user)) == 2


@pytest.mark.parametrize("text", ["listo", "mañana"])
def test_a_failed_send_has_one_effect_and_still_replies(chat, conn, admin, user, remind, text):
    item_id = repeating(conn, user)
    remind(item_id)

    chat.fails = True
    with pytest.raises(Unreachable):
        chat.write(text, to=REMINDER)
    chat.again()

    assert len(chat.said()) == 1
    assert [button["text"] for button in buttons(chat)] == ["Deshacer"]
    query = "SELECT snooze_revision FROM follow_up WHERE item_id = %s"
    [revision] = admin.execute(query, [item_id]).fetchone()
    assert (completions(admin, item_id)[1], revision) == ((1, 0) if text == "listo" else (0, 1))
