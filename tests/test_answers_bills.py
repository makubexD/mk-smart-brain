"""✓ on a repeating bill: the question for the amount, and the answer that records it as this time's payment."""

from decimal import Decimal

import pytest

from brain import callbacks, follow_up, ledger, occurrences
from brain.bot_api import Unreachable
from brain.db.session import as_user
from test_answers import chat, prompts_of  # noqa: F401  fixture
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_messages import LATER, NOW, admin, conn, create, no_holidays, user  # noqa: F401  fixtures

ASKED, ALREADY = "¿Cuánto fue? Luz", "Ya estaba hecho"
PAID = "Anotado: 80 soles"


def bill(conn, user):
    item_id = create(conn, user, "Luz")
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
