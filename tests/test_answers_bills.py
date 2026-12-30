"""✓ on a repeating bill: the question for the amount, and the answer that records it as this time's payment."""

from datetime import timedelta
from decimal import Decimal

import pytest

from brain import callbacks, follow_up, ledger, occurrences, prompts
from brain.bot_api import Unreachable
from brain.db.session import as_user
from test_answers import chat, prompts_of  # noqa: F401  fixture
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_line_facts import check_row
from test_messages import LATER, MON, NOW, admin, conn, create, no_holidays, user  # noqa: F401  fixtures
from test_tap_check import keyboard

ASKED, ALREADY = prompts.hinted("¿Cuánto fue? Luz"), "Ya estaba hecho"
PAID = "Anotado: 80 soles"
# The day before the check of Monday: not the day the answer arrives.
SUNDAY = MON - timedelta(days=1)


def bill(conn, user, **fields):
    item_id = create(conn, user, "Luz", **fields)
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "month")
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    return item_id


def ask(chat, admin, user, item_id, count=0):
    """Tap ✓, and give back the id of the question."""
    chat.tap(callbacks.pack(callbacks.DONE, item_id, count))
    assert chat.said() == [ASKED]
    return prompts_of(admin, user)[-1][0]


def due(conn, user, item_id):
    with as_user(conn, user):
        return occurrences.occurrence_of(conn, user, item_id).day


def entries(admin, item_id):
    query = "SELECT entry_type, amount FROM ledger_entry WHERE item_id = %s ORDER BY recorded_at, entry_type"
    return admin.execute(query, [item_id]).fetchall()


def buttons(chat):
    """Of the last message sent with any."""
    sent = [params for method, params in chat.fake.calls if method == "sendMessage" and params.get("reply_markup")]
    return [button for row in sent[-1]["reply_markup"].get("inline_keyboard", []) for button in row]


def test_the_amount_closes_this_occurrence_only(chat, conn, admin, user):
    item_id = bill(conn, user)
    first = due(conn, user, item_id)
    question = ask(chat, admin, user, item_id)
    assert entries(admin, item_id) == []

    chat.write("80", to=question)

    assert chat.said() == [PAID]
    assert entries(admin, item_id) == [("occurrence_payment", Decimal(80))]
    assert admin.execute("SELECT state FROM item WHERE id = %s", [item_id]).fetchone() == ("open",)
    assert (due(conn, user, item_id).year, due(conn, user, item_id).month) == (first.year, first.month + 1)


def test_two_questions_and_two_answers_are_one_payment(chat, conn, admin, user):
    item_id = bill(conn, user)
    one = ask(chat, admin, user, item_id)
    other = ask(chat, admin, user, item_id)

    chat.write("80", to=one)
    chat.write("80", to=other)

    assert chat.said() == [ALREADY]
    assert len(entries(admin, item_id)) == 1
    chat.tap(callbacks.pack(callbacks.DONE, item_id, 0))
    assert chat.said() == []  # the old button asks nothing


def test_a_question_left_open_after_a_tick_paid_is_refused(chat, conn, admin, user):
    item_id = bill(conn, user)
    question = ask(chat, admin, user, item_id)
    ledger.record(conn, user, item_id, LATER, "occurrence_payment", Decimal(80), "tg:tick:other", "PEN")

    chat.write("80", to=question)

    assert chat.said() == [ALREADY]
    assert len(entries(admin, item_id)) == 1


@pytest.mark.parametrize("text", ["mucho", "80 dólares"])
def test_what_cannot_be_recorded_asks_again(chat, conn, admin, user, text):
    item_id = bill(conn, user)
    question = ask(chat, admin, user, item_id)

    chat.write(text, to=question)

    assert chat.said() == [f"No entendí. {ASKED}"]
    assert entries(admin, item_id) == []
    chat.write("80", to=prompts_of(admin, user)[-1][0])
    assert chat.said() == [PAID]


def test_the_undo_reverses_the_entry_and_reopens_the_occurrence(chat, conn, admin, user):
    item_id = bill(conn, user)
    first = due(conn, user, item_id)
    chat.write("80", to=ask(chat, admin, user, item_id))
    [undo] = buttons(chat)

    chat.tap(undo["callback_data"])

    assert undo["text"] == "Deshacer"
    assert [kind for kind, _ in entries(admin, item_id)] == ["occurrence_payment", "reversal"]
    assert due(conn, user, item_id) == first


def test_a_failed_send_records_one_payment_and_still_replies(chat, conn, admin, user):
    item_id = bill(conn, user)
    question = ask(chat, admin, user, item_id)

    chat.fails = True
    with pytest.raises(Unreachable):
        chat.write("80", to=question)
    chat.again()

    assert chat.said() == [PAID]
    assert [button["text"] for button in buttons(chat)] == ["Deshacer"]
    assert len(entries(admin, item_id)) == 1


def test_a_bill_dropped_since_is_gone(chat, conn, admin, user):
    item_id = bill(conn, user)
    question = ask(chat, admin, user, item_id)
    ledger.drop(conn, user, item_id, "test:drop", LATER)

    chat.write("80", to=question)

    assert chat.said() == ["Eso ya no aplica"]
    assert entries(admin, item_id) == []


def toasts(chat):
    return [params.get("text") for method, params in chat.fake.calls if method == "answerCallbackQuery"]


def checked(conn, admin, user):
    """A bill of Sunday on the check of Monday, and the data of its «☐»."""
    item_id = bill(conn, user, on=SUNDAY)
    row = check_row(admin, user, MON)
    [[button]] = keyboard(conn, user, row, item_id)
    return item_id, row, button["callback_data"]


def tick(chat, admin, user, data):
    """Tap «☐», and give back the id of the question."""
    chat.tap(data)
    assert chat.said() == [ASKED]
    return prompts_of(admin, user)[-1][0]


def paid_on(admin, item_id):
    query = "SELECT done_on FROM completion WHERE item_id = %s AND undone_at IS NULL ORDER BY done_on"
    return [day for (day,) in admin.execute(query, [item_id])]


def test_a_tick_closes_the_occurrence_of_yesterday(chat, conn, admin, user):
    item_id, row, data = checked(conn, admin, user)
    first = due(conn, user, item_id)
    question = tick(chat, admin, user, data)
    assert entries(admin, item_id) == []

    chat.write("80", to=question)

    assert chat.said() == [PAID]
    assert paid_on(admin, item_id) == [SUNDAY]
    assert due(conn, user, item_id).month == first.month + 1
    [[button]] = keyboard(conn, user, row, item_id)
    assert button["text"] == "Deshacer: Foco"


def test_a_second_tick_is_already_done(chat, conn, admin, user):
    item_id, _, data = checked(conn, admin, user)
    one = tick(chat, admin, user, data)
    other = tick(chat, admin, user, data)
    chat.write("80", to=one)

    chat.write("80", to=other)
    assert chat.said() == [ALREADY]
    chat.tap(data)

    assert (chat.said(), toasts(chat)) == ([], [ALREADY])
    assert len(entries(admin, item_id)) == 1


def test_the_undo_of_a_tick_reverses_the_payment(chat, conn, admin, user):
    item_id, row, data = checked(conn, admin, user)
    first = due(conn, user, item_id)
    chat.write("80", to=tick(chat, admin, user, data))
    [[undo]] = keyboard(conn, user, row, item_id)

    chat.tap(undo["callback_data"])

    assert [kind for kind, _ in entries(admin, item_id)] == ["occurrence_payment", "reversal"]
    assert due(conn, user, item_id) == first


def test_todays_done_after_a_tick_closes_todays(chat, conn, admin, user):
    item_id, _, data = checked(conn, admin, user)
    first = due(conn, user, item_id)
    chat.write("80", to=tick(chat, admin, user, data))

    chat.write("80", to=ask(chat, admin, user, item_id))

    assert chat.said() == [PAID]
    assert paid_on(admin, item_id) == [SUNDAY, MON]
    assert due(conn, user, item_id).month == first.month + 2


def test_a_tick_of_a_day_that_moved_is_gone(chat, conn, admin, user):
    item_id, _, data = checked(conn, admin, user)
    question = tick(chat, admin, user, data)
    chat.write("80", to=ask(chat, admin, user, item_id))

    chat.write("80", to=question)
    assert chat.said() == ["Eso ya no aplica"]
    chat.tap(data)

    assert (chat.said(), toasts(chat)) == ([], ["Eso ya no aplica"])
    assert len(entries(admin, item_id)) == 1


def test_a_failed_send_of_a_tick_records_one_payment(chat, conn, admin, user):
    item_id, _, data = checked(conn, admin, user)
    question = tick(chat, admin, user, data)

    chat.fails = True
    with pytest.raises(Unreachable):
        chat.write("80", to=question)
    chat.again()

    assert chat.said() == [PAID]
    assert [button["text"] for button in buttons(chat)] == ["Deshacer"]
    assert len(entries(admin, item_id)) == 1
