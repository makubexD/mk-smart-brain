"""«Otra fecha»: the question it asks and the day that answers it, through the bot."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from brain import callbacks, follow_up, items, ledger, prompts, states
from brain.bot_api import Unreachable
from test_answers import chat, prompts_of  # noqa: F401  fixture
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_messages import (  # noqa: F401  `admin` and the like are fixtures
    LATER,
    MON,
    NOW,
    Queue,
    admin,
    conn,
    create,
    no_holidays,
    queue,
    repeating,
    user,
)  # fmt: skip
from test_tap_snooze import follow

GONE, ALREADY, UNDONE = "Eso ya no aplica", "Ya estaba hecho", "Deshecho"
ASKED, ASKED_ALL = prompts.hinted("¿Para qué día? Foco"), prompts.hinted("¿Para qué día las pospongo?")
SNOOZED = "Pospuesto para mié 4 mar"
ASK = "Foco\nSigue pendiente, ¿qué hago?"
CANCELLED = "Cancelado"
WEDNESDAY = MON + timedelta(days=2)


def held_until(admin, item_id):
    until = follow(admin, item_id)[0]
    return until and until.date()


def ask(chat, admin, user, item_id, revision=0):
    """Tap «Otra fecha», and give back the id of the question."""
    chat.tap(callbacks.pack(callbacks.ASK_SNOOZE_DATE, item_id, revision))
    assert chat.said() == [ASKED]
    return prompts_of(admin, user)[-1][0]


def buttons(chat):
    return [params for method, params in chat.fake.calls if method == "sendMessage"][0]["reply_markup"]


def test_a_date_snoozes_and_the_notice_undoes_it(chat, conn, admin, user):
    item_id = create(conn, user)
    question = ask(chat, admin, user, item_id)

    chat.write("el miércoles", to=question)

    assert chat.said() == [SNOOZED]
    assert held_until(admin, item_id) == WEDNESDAY
    assert prompts_of(admin, user) == [(question, True)]
    [[undo]] = buttons(chat)["inline_keyboard"]

    chat.tap(undo["callback_data"])

    assert held_until(admin, item_id) is None
    answer, edit = [params for method, params in chat.fake.calls if method != "getUpdates"]
    assert (answer["text"], edit["reply_markup"]) == (UNDONE, {"inline_keyboard": []})


@pytest.mark.parametrize("said", ["hoy", "ayer", "quizás"])
def test_a_day_that_will_not_do_asks_again(chat, conn, admin, user, said):
    item_id = create(conn, user)
    question = ask(chat, admin, user, item_id)

    chat.write(said, to=question)

    assert chat.said() == [f"No entendí. {ASKED}"]
    assert (held_until(admin, item_id), prompts_of(admin, user)[0]) == (None, (question, False))


def test_a_snooze_since_the_question_is_gone(chat, conn, admin, user):
    item_id = create(conn, user)
    question = ask(chat, admin, user, item_id)
    follow_up.snooze(conn, user, item_id, LATER, "hour", 0)

    chat.write("el miércoles", to=question)

    assert chat.said() == [GONE]
    assert follow(admin, item_id)[1:] == (1, 1)


def test_done_since_the_question_leaves_the_next_occurrence(chat, conn, admin, user):
    item_id = repeating(conn, user)
    question = ask(chat, admin, user, item_id)
    chat.tap(callbacks.pack(callbacks.DONE, item_id, 0))

    chat.write("el miércoles", to=question)

    assert chat.said() == [ALREADY]
    assert held_until(admin, item_id) is None


def test_a_skip_since_the_question_is_gone(chat, conn, admin, user):
    item_id = repeating(conn, user)
    question = ask(chat, admin, user, item_id)
    admin.execute("UPDATE follow_up SET skipped_at = %s WHERE item_id = %s", [LATER + timedelta(days=1), item_id])

    chat.write("el miércoles", to=question)

    assert chat.said() == [GONE]


@pytest.mark.parametrize("asked", ["snooze", "reschedule"])
def test_words_that_cannot_be_read_do_not_forget_a_done(chat, conn, admin, user, asked):
    item_id = repeating(conn, user)
    question = (ask if asked == "snooze" else ask_date)(chat, admin, user, item_id)
    states.done(conn, user, item_id, "other:1", LATER + timedelta(minutes=2))

    chat.write("quizás", to=question)

    assert chat.said() == [ALREADY]
    assert len(prompts_of(admin, user)) == 1


def test_a_date_for_all_says_gone_when_the_lines_are_held_for_less(chat, conn, admin, user, queue):
    items_, question = grouped(chat, conn, admin, user, queue)
    for item_id in items_:
        follow_up.snooze(conn, user, item_id, LATER, "hour", 0)

    chat.write("el miércoles", to=question)

    assert chat.said() == [GONE]
    assert prompts_of(admin, user) == [(question, False)]


def test_a_refused_line_does_not_hide_the_one_snoozed(chat, conn, admin, user, queue, monkeypatch):
    items_, question = grouped(chat, conn, admin, user, queue)
    snooze_in = follow_up.snooze_in

    def refuses_one(conn, user_id, item_id, *args):
        if item_id == items_[1]:
            raise ValueError("no instant")
        return snooze_in(conn, user_id, item_id, *args)

    monkeypatch.setattr(follow_up, "snooze_in", refuses_one)

    chat.write("el miércoles", to=question)

    assert chat.said() == [SNOOZED, "No pude posponer: Pan"]
    assert prompts_of(admin, user) == [(question, True)]


def test_a_date_for_all_says_gone_when_the_lines_are_held_for_longer(chat, conn, admin, user, queue):
    items_, question = grouped(chat, conn, admin, user, queue)
    for item_id in items_:
        follow_up.snooze(conn, user, item_id, LATER, "date", 0, MON + timedelta(days=4))

    chat.write("el miércoles", to=question)

    assert chat.said() == [GONE]
    assert prompts_of(admin, user) == [(question, False)]


def test_an_old_payment_of_an_overdue_bill_closes_the_date_question(chat, conn, admin, user):
    item_id = create(conn, user, on=MON - timedelta(days=60))
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "month")
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    question = ask_date(chat, admin, user, item_id)
    ledger.record(
        conn, user, item_id, LATER + timedelta(minutes=2), "occurrence_payment", Decimal(80), "tg:paid:other", "PEN"
    )
    before = dated(admin, item_id)

    chat.write("el miércoles", to=question)

    assert chat.said() == [ALREADY]
    assert dated(admin, item_id) == before


def test_other_date_on_a_message_with_no_date_is_refused_when_repeating(chat, conn, admin, user):
    item_id = repeating(conn, user)
    message = {"message_id": 7, "date": 0, "chat": {"id": chat.sender_id, "type": "private"}}
    data = callbacks.pack(callbacks.ASK_NEW_DATE, item_id, 0)

    chat._deliver("callback_query", {"id": "cb", "from": {"id": chat.sender_id}, "message": message, "data": data})

    assert chat.said() == []
    assert prompts_of(admin, user) == []


@pytest.mark.parametrize("code", [callbacks.ASK_SNOOZE_DATE, callbacks.ASK_NEW_DATE])
def test_a_button_of_another_revision_asks_nothing(chat, conn, admin, user, code):
    item_id = create(conn, user)

    chat.tap(callbacks.pack(code, item_id, 99999999999))

    assert chat.said() == []
    assert prompts_of(admin, user) == []


def test_after_the_limit_keep_or_drop_is_asked_also_on_a_repeat(chat, conn, admin, user):
    item_id = create(conn, user)
    for revision in range(2):
        follow_up.snooze(conn, user, item_id, LATER, "hour", revision)
    question = ask(chat, admin, user, item_id, revision=2)

    chat.fails = True
    with pytest.raises(Unreachable):
        chat.write("el miércoles", to=question)
    chat.again()

    assert chat.said() == [SNOOZED, ASK]
    assert follow(admin, item_id)[1:] == (3, 3)


def grouped(chat, conn, admin, user, queue):
    """Two items in one message, whose «Posponer todo» asks a day: their ids and the question."""
    items = [create(conn, user), create(conn, user, "Pan", on=date(2026, 3, 6))]
    queue.send(*[queue.row(item_id) for item_id in items])
    admin.execute("UPDATE sent_message SET provider_message_id = '7' WHERE user_id = %s", [user])
    chat.tap(callbacks.pack(callbacks.ASK_SNOOZE_ALL_DATE))
    assert chat.said() == [ASKED_ALL]
    return items, prompts_of(admin, user)[-1][0]


def test_a_date_for_all_snoozes_every_line_once(chat, conn, admin, user, queue):
    items, question = grouped(chat, conn, admin, user, queue)

    chat.fails = True
    with pytest.raises(Unreachable):
        chat.write("el miércoles", to=question)
    chat.again()

    assert chat.said() == [SNOOZED]
    assert [follow(admin, item_id)[1] for item_id in items] == [1, 1]
    assert [held_until(admin, item_id) for item_id in items] == [WEDNESDAY] * 2
    assert prompts_of(admin, user) == [(question, True)]


def test_today_for_all_asks_again(chat, conn, admin, user, queue):
    items, question = grouped(chat, conn, admin, user, queue)

    chat.write("hoy", to=question)

    assert chat.said() == [f"No entendí. {ASKED_ALL}"]
    assert [held_until(admin, item_id) for item_id in items] == [None, None]


def test_a_date_for_all_of_closed_lines_is_gone(chat, conn, admin, user, queue):
    items, question = grouped(chat, conn, admin, user, queue)
    for number, item_id in enumerate(items):
        states.done(conn, user, item_id, f"other:{number}", LATER)

    chat.write("el miércoles", to=question)

    assert chat.said() == [GONE]
    assert prompts_of(admin, user) == [(question, False)]


ASKED_DATE = prompts.hinted("¿Cuál es la nueva fecha? Foco")


def ask_date(chat, admin, user, item_id):
    """Tap «Otra fecha» on keep or drop, and give back the id of the question."""
    chat.tap(callbacks.pack(callbacks.ASK_NEW_DATE, item_id, 0))
    assert chat.said() == [ASKED_DATE]
    [edit] = [params for method, params in chat.fake.calls if method == "editMessageReplyMarkup"]
    assert edit["reply_markup"] == {"inline_keyboard": []}
    return prompts_of(admin, user)[-1][0]


def dated(admin, item_id):
    return admin.execute("SELECT first_day FROM item_date WHERE item_id = %s", [item_id]).fetchone()[0]


def test_the_date_moves_once_and_the_reply_shows_both(chat, conn, admin, user):
    item_id = create(conn, user)
    question = ask_date(chat, admin, user, item_id)

    chat.fails = True
    with pytest.raises(Unreachable):
        chat.write("el miércoles", to=question)
    assert dated(admin, item_id) == WEDNESDAY
    chat.again()

    assert chat.said() == ["Nueva fecha: mié 4 mar"]
    assert dated(admin, item_id) == WEDNESDAY


def test_the_reply_names_the_date_before(chat, conn, admin, user):
    item_id = create(conn, user)
    question = ask_date(chat, admin, user, item_id)

    chat.write("el miércoles", to=question)

    assert chat.said() == ["Nueva fecha: mié 4 mar (antes vie 6 mar)"]


def test_an_item_with_no_date_gets_one(chat, conn, admin, user):
    item_id = items.create(conn, user, NOW, "Foco").item_id
    question = ask_date(chat, admin, user, item_id)

    chat.write("el miércoles", to=question)

    assert chat.said() == ["Nueva fecha: mié 4 mar"]
    assert dated(admin, item_id) == WEDNESDAY


def test_a_day_past_the_next_occurrence_asks_again(chat, conn, admin, user):
    item_id = repeating(conn, user)
    question = ask_date(chat, admin, user, item_id)

    chat.write("20 mar", to=question)

    assert chat.said() == [f"No entendí. {ASKED_DATE}"]
    assert prompts_of(admin, user)[0] == (question, False)


@pytest.mark.parametrize("since", ["done", "snoozed"])
def test_an_item_done_or_snoozed_since_is_gone(chat, conn, admin, user, since):
    item_id = create(conn, user)
    question = ask_date(chat, admin, user, item_id)
    if since == "done":
        states.done(conn, user, item_id, "other:1", LATER)
    else:
        follow_up.snooze(conn, user, item_id, LATER, "hour", 0)

    chat.write("el miércoles", to=question)

    assert chat.said() == [GONE]
    assert dated(admin, item_id) == date(2026, 3, 6)


def test_done_since_leaves_the_next_occurrence_where_it_is(chat, conn, admin, user):
    item_id = repeating(conn, user)
    question = ask_date(chat, admin, user, item_id)
    chat.tap(callbacks.pack(callbacks.DONE, item_id, 0))
    moved = dated(admin, item_id)

    chat.write("el miércoles", to=question)

    assert chat.said() == [ALREADY]
    assert dated(admin, item_id) == moved


def remind_again(queue, item_id):
    queue.send(queue.row(item_id), delivered_at=LATER + timedelta(minutes=2))


@pytest.mark.parametrize("asked", ["snooze", "reschedule"])
def test_a_newer_reminder_since_the_question_leaves_a_repeating_item(chat, conn, admin, user, queue, asked):
    item_id = repeating(conn, user)
    question = (ask if asked == "snooze" else ask_date)(chat, admin, user, item_id)
    before = dated(admin, item_id)
    remind_again(queue, item_id)

    chat.write("el miércoles", to=question)

    assert chat.said() == [GONE]
    assert (held_until(admin, item_id), dated(admin, item_id)) == (None, before)


def test_a_newer_reminder_since_the_question_of_a_one_off_item_still_snoozes(chat, conn, admin, user, queue):
    item_id = create(conn, user)
    question = ask(chat, admin, user, item_id)
    remind_again(queue, item_id)

    chat.write("el miércoles", to=question)

    assert held_until(admin, item_id) == WEDNESDAY


def test_other_date_on_a_notice_older_than_a_reminder_asks_nothing(chat, conn, admin, user, queue):
    item_id = repeating(conn, user)
    remind_again(queue, item_id)

    chat.tap(callbacks.pack(callbacks.ASK_NEW_DATE, item_id, 0))

    assert chat.said() == []
    assert prompts_of(admin, user) == []


def test_a_line_with_no_allowed_instant_does_not_break_the_reply(chat, conn, admin, user, queue, monkeypatch):
    items_, question = grouped(chat, conn, admin, user, queue)
    follow_up.snooze(conn, user, items_[1], LATER, "hour", 0)
    wanted = follow_up.date_snooze_until

    def refuses_one(conn, user_id, item_id, *args):
        if item_id == items_[1]:
            raise ValueError("no instant")
        return wanted(conn, user_id, item_id, *args)

    monkeypatch.setattr(follow_up, "date_snooze_until", refuses_one)

    chat.write("el miércoles", to=question)

    assert chat.said() == [SNOOZED]
    assert prompts_of(admin, user) == [(question, True)]


def ask_from_keep_or_drop(chat, admin, user, item_id):
    """Snooze up to the limit, tap «Otra fecha» on the bot's own question, and give back the id of the date one."""
    chat.tap(callbacks.pack(callbacks.ASK_NEW_DATE, item_id, 3))
    return prompts_of(admin, user)[-1][0]


def snoozed_to_the_limit(conn, user, item_id):
    for revision in range(3):
        follow_up.snooze(conn, user, item_id, LATER, "hour", revision)


def nothing(conn, admin, user, item_id):
    pass


def finished(conn, admin, user, item_id):
    states.done(conn, user, item_id, "k", LATER + timedelta(minutes=2))


def skipped_over(conn, admin, user, item_id):
    admin.execute("UPDATE follow_up SET skipped_at = %s WHERE item_id = %s", [LATER + timedelta(days=1), item_id])


def reminded_again(conn, admin, user, item_id):
    queue = Queue(admin, conn, user)
    queue.send(queue.row(item_id), delivered_at=LATER + timedelta(days=1))


def snoozed_again(conn, admin, user, item_id):
    follow_up.snooze(conn, user, item_id, LATER, "tomorrow", 3)


def kept_meanwhile(conn, admin, user, item_id):
    follow_up.keep(conn, user, item_id, LATER)


def moved_meanwhile(conn, admin, user, item_id):
    follow_up.reschedule(conn, user, item_id, LATER, LATER.date() + timedelta(days=3))


@pytest.mark.parametrize(
    ("make", "meanwhile", "asked"),
    [
        (create, nothing, True),
        (create, finished, False),
        (repeating, finished, False),
        (repeating, skipped_over, False),
        (repeating, reminded_again, False),
        (create, snoozed_again, False),
        (create, kept_meanwhile, False),
        (create, moved_meanwhile, False),
    ],
)
def test_cancel_asks_keep_or_drop_again_only_while_it_holds(chat, conn, admin, user, make, meanwhile, asked):
    item_id = make(conn, user)
    snoozed_to_the_limit(conn, user, item_id)
    question = ask_from_keep_or_drop(chat, admin, user, item_id)
    meanwhile(conn, admin, user, item_id)
    expected = [CANCELLED, ASK] if asked else [CANCELLED]

    chat.write("cancelar", to=question)

    assert chat.said() == expected
    chat.again()
    assert chat.said() == expected
