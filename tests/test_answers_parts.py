"""«Fecha de regreso» and «Día del mes»: the question each asks and the reply that confirms the part."""

from datetime import date

import pytest

from brain import callbacks, capture
from brain.bot_api import Unreachable
from brain.db.session import as_user
from test_answers import chat, prompts_of  # noqa: F401  fixture
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_messages import LATER, admin, conn, no_holidays, user  # noqa: F401  fixtures

GONE = "Eso ya no aplica"
TRIP, PAY_DAY = "¿Qué día vuelves?", "¿Qué día del mes te pagan? (1 a 31)"


def offered(conn, user, message, kind):
    result = capture.capture(conn, user, LATER, message, "telegram", 1)
    return next(part for part in result.parts if part.kind == kind)


def ask(chat, admin, user, part, question):
    """Tap the button of the part, and give back the id of the question."""
    chat.tap(callbacks.pack(callbacks.ASK_PART, part.id))
    assert chat.said() == [question]
    return prompts_of(admin, user)[-1][0]


def status(admin, part):
    return admin.execute("SELECT status FROM capture_part WHERE id = %s", [part.id]).fetchone()[0]


def trips(admin, user):
    query = "SELECT last_day FROM trip WHERE user_id = %s"
    return [day for (day,) in admin.execute(query, [user])]


def test_a_return_day_adds_the_trip_once(chat, conn, admin, user):
    part = offered(conn, user, "viajo el 10", "trip")
    question = ask(chat, admin, user, part, TRIP)

    chat.fails = True
    with pytest.raises(Unreachable):
        chat.write("el 14", to=question)
    chat.again()

    [said] = chat.said()
    assert said.startswith("Guardado:")
    assert (status(admin, part), trips(admin, user)) == ("confirmed", [date(2026, 3, 14)])


def test_a_day_before_the_start_asks_again(chat, conn, admin, user):
    part = offered(conn, user, "viajo el 10", "trip")
    question = ask(chat, admin, user, part, TRIP)

    chat.write("el 5 de marzo", to=question)

    assert chat.said() == [f"No entendí. {TRIP}"]
    assert (status(admin, part), trips(admin, user)) == ("offered", [])


def test_a_day_of_the_month_makes_the_pay_item_and_the_wait(chat, conn, admin, user):
    part = offered(conn, user, "cuando me paguen comprar zapatos", "pay_item")
    question = ask(chat, admin, user, part, PAY_DAY)

    chat.write("el 15", to=question)

    query = (
        "SELECT i.title FROM follow_up AS f JOIN item AS i ON i.id = f.waits_for_item_id WHERE f.user_id = %s"
    )
    assert [title for (title,) in admin.execute(query, [user])] == ["Cobrar sueldo"]
    assert status(admin, part) == "confirmed"


def test_a_part_confirmed_since_is_gone(chat, conn, admin, user):
    part = offered(conn, user, "cuando me paguen comprar zapatos", "pay_item")
    question = ask(chat, admin, user, part, PAY_DAY)
    with as_user(conn, user):
        capture.confirm_part_in(conn, user, part.id, LATER, 15)

    chat.write("20", to=question)
    assert chat.said() == [GONE]

    chat.tap(callbacks.pack(callbacks.ASK_PART, part.id))
    assert chat.said() == []
    assert [params["text"] for method, params in chat.fake.calls if method == "answerCallbackQuery"] == [GONE]
