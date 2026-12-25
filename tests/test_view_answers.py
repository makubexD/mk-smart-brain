"""The questions an item's view asks, and the view their answers bring (spec-telegram.md section 5)."""

from datetime import date

import pytest

from brain import callbacks, states
from test_answers import chat, prompts_of  # noqa: F401  fixture
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_messages import (  # noqa: F401  `admin` and the like are fixtures
    LATER, admin, conn, create, no_holidays, queue, user,
)  # fmt: skip
from test_view_taps import BACK, DONE, DROP, EDIT, PLACE, SNOOZE, UNDO

DAY = "20 de marzo"


def tap(chat, item_id, action, *values):
    chat.tap(callbacks.pack(callbacks.VIEW_ACT, item_id, action, *values))


def views(chat):
    """The buttons of each message said with a view."""
    return [
        [[button["text"] for button in row] for row in params["reply_markup"]["inline_keyboard"]]
        for method, params in chat.fake.calls
        if method == "sendMessage"
    ]


def follow(admin, item_id):
    query = "SELECT paused_until, snooze_count FROM follow_up WHERE item_id = %s"
    return admin.execute(query, [item_id]).fetchone()


def test_a_date_to_snooze_to_brings_the_view_and_so_does_a_repeat(chat, conn, admin, user):
    item_id = create(conn, user)
    tap(chat, item_id, callbacks.ASK_SNOOZE_DATE, 0)
    [(question, _)] = prompts_of(admin, user)

    chat.write(DAY, to=question)

    assert follow(admin, item_id)[1] == 1
    assert views(chat) == [[[DONE, SNOOZE, DROP], [EDIT], [UNDO], [BACK]]]
    [said] = [params for method, params in chat.fake.calls if method == "sendMessage"]
    assert said["text"].startswith("Foco")
    assert said["reply_markup"]["inline_keyboard"][-1][0]["callback_data"] == callbacks.pack(callbacks.LIST, *PLACE)

    chat.again()

    assert views(chat) == [[[DONE, SNOOZE, DROP], [EDIT], [UNDO], [BACK]]]
    assert follow(admin, item_id)[1] == 1


def test_a_new_date_from_keep_or_drop_brings_the_view(chat, conn, admin, user):
    item_id = create(conn, user)
    query = "SELECT first_day FROM item_date WHERE item_id = %s"
    tap(chat, item_id, callbacks.ASK_NEW_DATE, 0, 0)
    [(question, _)] = prompts_of(admin, user)

    chat.write(DAY, to=question)

    assert admin.execute(query, [item_id]).fetchone()[0] == date(2026, 3, 20)
    assert views(chat) == [[[DONE, SNOOZE, DROP], [EDIT], [BACK]]]
    chat.again()
    assert views(chat) == [[[DONE, SNOOZE, DROP], [EDIT], [BACK]]]


def test_a_snooze_asked_by_a_reminder_is_answered_as_before(chat, conn, admin, user):
    item_id = create(conn, user)
    chat.tap(callbacks.pack(callbacks.ASK_SNOOZE_DATE, item_id, 0))
    [(question, _)] = prompts_of(admin, user)

    chat.write(DAY, to=question)

    assert chat.said() == ["Pospuesto para vie 20 mar"]


VIEW_LABELS = [[DONE, SNOOZE, DROP], [EDIT], [BACK]]
GONE = "Eso ya no aplica"


def asked(chat, admin, user, item_id, action):
    tap(chat, item_id, action)
    return prompts_of(admin, user)[-1][0]


def texts_of(chat):
    return [params["text"] for method, params in chat.fake.calls if method == "sendMessage"]


def content(admin, item_id):
    return admin.execute("SELECT title, note, updated_at FROM item WHERE id = %s", [item_id]).fetchone()


def test_a_title_from_the_view_brings_the_view_and_a_repeat_changes_nothing(chat, conn, admin, user):
    item_id = create(conn, user)
    question = asked(chat, admin, user, item_id, callbacks.ASK_TITLE)

    chat.write("Foco nuevo", to=question)

    [said] = texts_of(chat)
    assert said.startswith("Foco nuevo\n")
    assert views(chat) == [VIEW_LABELS]
    stored = content(admin, item_id)

    chat.again()

    assert (texts_of(chat), content(admin, item_id)) == ([said], stored)


def test_a_note_is_set_and_replaced(chat, conn, admin, user):
    item_id = create(conn, user)

    for note in ("Llevar el recibo", "Pedir factura"):
        chat.write(note, to=asked(chat, admin, user, item_id, callbacks.ASK_NOTE))

        assert content(admin, item_id)[1] == note
        assert f"Nota: {note}" in texts_of(chat)[0]


@pytest.mark.parametrize(
    ("action", "answer"),
    [(callbacks.ASK_NOTE, "   "), (callbacks.ASK_NOTE, "a" * 10_001), (callbacks.ASK_TITLE, "a" * 10_001)],
    ids=["a blank note", "a long note", "a long title"],
)
def test_an_answer_that_cannot_be_kept_is_asked_again(chat, conn, admin, user, action, answer):
    item_id = create(conn, user)
    question = asked(chat, admin, user, item_id, action)

    chat.write(answer, to=question)

    [said] = texts_of(chat)
    assert said.startswith("No entendí.")
    assert content(admin, item_id)[:2] == ("Foco", None)


def test_a_note_for_a_dropped_item_is_gone(chat, conn, admin, user):
    item_id = create(conn, user)
    question = asked(chat, admin, user, item_id, callbacks.ASK_NOTE)
    states.drop(conn, user, item_id, LATER)

    chat.write("Llevar el recibo", to=question)

    assert texts_of(chat) == [GONE]
    assert content(admin, item_id)[1] is None
