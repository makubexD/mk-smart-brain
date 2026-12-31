"""Snooze, its undo and «Posponer todo», tapped on a reminder."""

import re
import uuid
from datetime import timedelta

from brain import callbacks, follow_up, item_taps, layout, states
from brain.channel import Line
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_messages import (  # noqa: F401  `admin` and the like are fixtures
    LATER,
    NOW,
    admin,
    at,
    conn,
    create,
    no_holidays,
    queue,
    repeating,
    user,
)  # fmt: skip
from test_tap_done import GONE, press  # noqa: F401  fixture

SNOOZED = "⏰ Pospuesto"
UNTIL = f"{SNOOZED} · aviso "


def tap(conn, user_id, code, *parts, when=LATER, message_id=""):
    return item_taps.tap(conn, user_id, when, *callbacks.unpack(callbacks.pack(code, *parts)), message_id)


def snooze(conn, user_id, item_id, revision=0, choice=callbacks.SNOOZE_HOUR, when=LATER):
    return tap(conn, user_id, callbacks.SNOOZE, item_id, choice, revision, when=when)


def follow(admin, item_id):
    query = "SELECT paused_until, snooze_count, snooze_revision FROM follow_up WHERE item_id = %s"
    return admin.execute(query, [item_id]).fetchone()


def test_one_tap_snoozes_and_the_line_offers_the_undo(press, conn, admin, user, queue):
    item_id = create(conn, user)
    queue.send(queue.row(item_id))
    admin.execute("UPDATE sent_message SET provider_message_id = '7' WHERE user_id = %s", [user])

    calls = press(callbacks.pack(callbacks.SNOOZE, item_id, callbacks.SNOOZE_HOUR, 0))

    assert follow(admin, item_id)[0] is not None
    assert [method for method, _ in calls] == ["answerCallbackQuery", "editMessageText"]
    assert re.search(rf"{UNTIL}\w+ \d+ \w+ \d\d:\d\d$", calls[1][1]["text"])
    [[undo]] = calls[1][1]["reply_markup"]["inline_keyboard"]
    assert undo["text"] == "Deshacer"

    calls = press(undo["callback_data"], update_id=2)

    assert follow(admin, item_id)[:2] == (None, 0)
    assert SNOOZED not in calls[1][1]["text"]


def test_the_same_tap_twice_is_one_snooze(conn, admin, user):
    item_id = create(conn, user)
    snooze(conn, user, item_id)
    stored = follow(admin, item_id)

    assert snooze(conn, user, item_id).toast == SNOOZED
    assert follow(admin, item_id) == stored


def test_an_old_undo_after_a_later_snooze_changes_nothing(conn, admin, user):
    item_id = create(conn, user)
    snooze(conn, user, item_id)
    snooze(conn, user, item_id, revision=1, choice=callbacks.SNOOZE_TOMORROW)
    stored = follow(admin, item_id)

    assert tap(conn, user, callbacks.UNDO_SNOOZE, item_id, 1).toast == GONE
    assert follow(admin, item_id) == stored


def test_the_third_snooze_asks_and_so_does_a_repeat_of_it(conn, user):
    item_id = create(conn, user)
    assert snooze(conn, user, item_id).follow_ups == ()
    assert snooze(conn, user, item_id, revision=1).follow_ups == ()

    [(text, [row])] = snooze(conn, user, item_id, revision=2).follow_ups

    assert text == "Foco\nSigue pendiente, ¿qué hago?"
    assert [button["text"] for button in row] == ["Mantener", "Otra fecha", "Dejar"]
    assert row[0]["callback_data"] == callbacks.pack(callbacks.KEEP, item_id, 3)
    assert len(snooze(conn, user, item_id, revision=2).follow_ups) == 1


def test_an_item_that_is_never_asked_about_is_not(conn, admin, user):
    item_id = create(conn, user)
    follow_up.set_on_ignore(conn, user, item_id, NOW, "never")
    admin.execute("UPDATE follow_up SET snooze_count = 5 WHERE item_id = %s", [item_id])

    assert snooze(conn, user, item_id).follow_ups == ()


def test_an_item_done_is_not_snoozed(conn, admin, user):
    item_id = create(conn, user)
    states.done(conn, user, item_id, "other:1", LATER)

    assert snooze(conn, user, item_id).toast == GONE
    assert follow(admin, item_id)[0] is None


def test_later_is_offered_only_while_there_is_time_left(conn, admin, user):
    item_id = create(conn, user)
    night = at(23, day=LATER.date())

    assert snooze(conn, user, item_id, choice=callbacks.SNOOZE_LATER, when=night).toast == GONE
    row, _back = tap(conn, user, callbacks.SHOW_SNOOZE_ALL, when=night).keyboard

    assert [button["text"] for button in row] == ["1 hora", "Mañana", "Otra fecha"]
    assert follow(admin, item_id)[0] is None


def test_more_shows_only_the_snoozes_offered():
    line = Line(uuid.uuid4(), uuid.uuid4(), "reminder", "Foco", "live", None, 1, (), ())
    facts = layout.Facts(0, 0, 0, False, False, None, None, None, False)

    snoozes, _ = layout.options(line, facts, ("hour", "tomorrow", "date"))

    assert [button["text"] for button in snoozes] == ["1 hora", "Mañana", "Otra fecha"]


def test_snooze_all_leaves_a_line_already_done(press, conn, admin, user, queue):
    first, second = create(conn, user, "Uno"), create(conn, user, "Dos")
    done_item = repeating(conn, user)
    queue.send(queue.row(first), queue.row(second), queue.row(done_item))
    admin.execute("UPDATE sent_message SET provider_message_id = '7' WHERE user_id = %s", [user])
    states.done(conn, user, done_item, "other:2", LATER)

    calls = press(callbacks.pack(callbacks.SHOW_SNOOZE_ALL))
    assert [method for method, _ in calls] == ["answerCallbackQuery", "editMessageReplyMarkup"]
    row, _back = calls[1][1]["reply_markup"]["inline_keyboard"]

    press(row[0]["callback_data"], update_id=2)

    assert [follow(admin, item)[1] for item in (first, second, done_item)] == [1, 1, 0]


def test_snooze_all_on_a_message_not_sent_here_is_gone(conn, user):
    assert tap(conn, user, callbacks.SNOOZE_ALL, callbacks.SNOOZE_HOUR, message_id="999").toast == GONE


def test_a_tap_after_the_pause_ended_is_gone(conn, user):
    item_id = create(conn, user)
    snooze(conn, user, item_id)

    assert snooze(conn, user, item_id, when=LATER + timedelta(days=2)).toast == GONE
