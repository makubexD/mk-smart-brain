"""A swipe-reply to a reminder, through the bot: a done word, a date, or words for its note."""

from datetime import timedelta

import pytest

from brain import callbacks, follow_up, items, layout, ledger, lists, states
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


def note(admin, item_id):
    return admin.execute("SELECT note FROM item WHERE id = %s", [item_id]).fetchone()[0]


def toasts(chat):
    return [params.get("text") for method, params in chat.fake.calls if method == "answerCallbackQuery"]


def noted(chat, conn, user, remind, text, **fields):
    """An item with its reminder, answered with `text`. Its id and the data of the undo."""
    item_id = create(conn, user, **fields)
    remind(item_id)
    chat.write(text, to=REMINDER)
    [undo] = buttons(chat)
    return item_id, undo["callback_data"]


def test_other_words_go_on_a_new_line_of_the_note(chat, conn, admin, user, remind):
    item_id, _ = noted(chat, conn, user, remind, "comprar pan", note="antes")

    assert chat.said() == ["Anotado en «Foco»: comprar pan"]
    assert note(admin, item_id) == "antes\ncomprar pan"
    assert titles(admin, user) == ["Foco"]


def test_several_lines_are_one_and_are_undone(chat, conn, admin, user, remind):
    item_id, undo = noted(chat, conn, user, remind, "  una\ndos\r\ntres ", note="antes")
    assert note(admin, item_id) == "antes\nuna dos tres"

    chat.tap(undo)

    assert toasts(chat) == ["Quitado de la nota"]
    assert note(admin, item_id) == "antes"


def test_the_undo_removes_one_equal_line_and_only_once(chat, conn, admin, user, remind):
    item_id, undo = noted(chat, conn, user, remind, "igual", note="igual")

    chat.tap(undo)
    chat.again()
    assert note(admin, item_id) == "igual"
    chat.tap(undo)

    assert toasts(chat) == [GONE]
    assert note(admin, item_id) == "igual"


@pytest.mark.parametrize("close", [states.done, states.drop], ids=["done", "dropped"])
def test_a_closed_item_gets_the_note(chat, conn, admin, user, remind, close):
    item_id = create(conn, user)
    remind(item_id)
    close(conn, user, item_id, *(["other:1"] if close is states.done else []), LATER)

    chat.write("llegó tarde", to=REMINDER)

    assert note(admin, item_id) == "llegó tarde"


def test_the_same_update_adds_the_line_once_and_still_replies(chat, conn, admin, user, remind):
    item_id = create(conn, user)
    remind(item_id)

    chat.fails = True
    with pytest.raises(Unreachable):
        chat.write("una sola", to=REMINDER)
    chat.again()

    assert chat.said() == ["Anotado en «Foco»: una sola"]
    assert [button["text"] for button in buttons(chat)] == ["Deshacer"]
    assert note(admin, item_id) == "una sola"


def test_a_full_note_is_unchanged(chat, conn, admin, user, remind):
    item_id = create(conn, user)
    full = "a" * (lists.MAX_TEXT - 2)
    with as_user(conn, user):
        items.edit_in(conn, user, item_id, NOW, note=full)
    remind(item_id)

    chat.write("de más", to=REMINDER)

    assert chat.said() == ["La nota está llena; no lo guardé"]
    assert note(admin, item_id) == full


def test_a_long_line_is_cut_in_the_reply_and_kept_whole(chat, conn, admin, user, remind, caplog):
    item_id = create(conn, user)
    remind(item_id)
    text = "secreto " * 512

    chat.write(text, to=REMINDER)

    [said] = chat.said()
    assert layout.fits(said) and said.endswith("…")
    assert note(admin, item_id) == text.strip()
    assert "secreto" not in caplog.text
