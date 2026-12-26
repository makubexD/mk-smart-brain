"""«Más», «Volver», drop, keep, skip and the change of turn."""

from datetime import timedelta
from decimal import Decimal

import pytest

from brain import callbacks, follow_up, item_taps, items, ledger, lists, states
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_messages import (  # noqa: F401  `admin` and the like are fixtures
    LATER,
    MON,
    NOW,
    admin,
    conn,
    create,
    no_holidays,
    queue,
    repeating,
    user,
)  # fmt: skip
from test_tap_done import ALREADY, GONE, completions, entries, money, press, state  # noqa: F401  `press` is a fixture
from test_tap_snooze import follow, snooze, tap


def stored(admin, item_id):
    return state(admin, item_id), completions(admin, item_id), follow(admin, item_id)


def occurrence(admin, item_id):
    return admin.execute("SELECT first_day FROM item_date WHERE item_id = %s", [item_id]).fetchone()[0]


@pytest.mark.parametrize(
    ("code", "parts"),
    [
        (callbacks.DONE, (0,)),
        (callbacks.SNOOZE, (callbacks.SNOOZE_HOUR, 0)),
        (callbacks.MORE, ()),
        (callbacks.DROP, ()),
        (callbacks.KEEP, (0,)),
    ],
)
def test_a_dropped_item_takes_no_button(conn, admin, user, code, parts):
    item_id = create(conn, user)
    states.drop(conn, user, item_id, LATER)
    before = stored(admin, item_id)

    assert tap(conn, user, code, item_id, *parts).toast == GONE
    assert stored(admin, item_id) == before


def test_an_item_done_is_not_dropped(conn, admin, user):
    item_id = create(conn, user)
    states.done(conn, user, item_id, "other:1", LATER)

    assert tap(conn, user, callbacks.DROP, item_id).toast == ALREADY
    assert state(admin, item_id) == "done"


def test_a_drop_and_its_undo(conn, admin, user):
    item_id = create(conn, user)

    tap(conn, user, callbacks.DROP, item_id)
    assert state(admin, item_id) == "dropped"

    tap(conn, user, callbacks.UNDO_DROP, item_id)
    assert state(admin, item_id) == "open"
    assert tap(conn, user, callbacks.UNDO_DROP, item_id).toast == GONE


@pytest.mark.parametrize(
    ("direction", "buttons"),
    [
        ("owe", ["Dejar y mantener saldo", "Me lo perdonaron"]),
        ("held", ["Dejar y mantener saldo"]),
    ],
)
def test_dropping_with_a_balance_asks_first(conn, admin, user, direction, buttons):
    item_id = money(conn, user, direction)

    [(text, [row])] = tap(conn, user, callbacks.DROP, item_id).follow_ups

    assert text == "Queda un saldo de 50 soles. ¿Qué pasó?"
    assert [button["text"] for button in row] == buttons
    assert state(admin, item_id) == "open"


def test_a_drop_that_keeps_the_balance(conn, admin, user):
    item_id = money(conn, user, "owe")

    assert tap(conn, user, callbacks.DROP_KEEPING_BALANCE, item_id).keyboard == []
    assert (state(admin, item_id), entries(admin, item_id)) == ("dropped", ["principal"])


def test_a_forgiving_drop_undone_owes_again(conn, admin, user):
    item_id = money(conn, user, "owe")
    tap(conn, user, callbacks.DROP_FORGIVING, item_id, 1)
    (completion_id,) = admin.execute("SELECT id FROM completion WHERE item_id = %s", [item_id]).fetchone()

    tap(conn, user, callbacks.UNDO_DONE, item_id, completion_id)

    assert state(admin, item_id) == "open"
    assert ledger.balance(conn, user, item_id).outstanding == Decimal(50)


def test_forgiving_a_changed_balance_asks_again(conn, admin, user):
    item_id = money(conn, user, "owe")
    [(_, [row])] = tap(conn, user, callbacks.DROP, item_id).follow_ups
    ledger.record(conn, user, item_id, NOW, "repayment", Decimal(20), f"part:{item_id}")

    result = item_taps.tap(conn, user, LATER, *callbacks.unpack(row[1]["callback_data"]))

    assert (result.toast, result.keyboard) == ("El saldo cambió", [])
    [(text, _)] = result.follow_ups
    assert text == "Queda un saldo de 30 soles. ¿Qué pasó?"
    assert (state(admin, item_id), entries(admin, item_id)) == ("open", ["principal", "repayment"])


def test_a_forgiving_drop_without_a_revision_is_gone(conn, admin, user):
    item_id = money(conn, user, "owe")

    assert tap(conn, user, callbacks.DROP_FORGIVING, item_id).toast == GONE
    assert (state(admin, item_id), entries(admin, item_id)) == ("open", ["principal"])


def test_dropping_an_awaited_item_says_who_waited(conn, user):
    awaited, waiting = create(conn, user, "Plano"), create(conn, user, "Obra")
    follow_up.set_wait(conn, user, waiting, NOW, awaited)

    [(said, keyboard)] = tap(conn, user, callbacks.DROP, awaited).follow_ups

    assert (said, keyboard) == ("Ya no esperan a «Plano»: Obra", [])


def test_skipping_twice_moves_once(conn, admin, user):
    item_id = repeating(conn, user)
    first = occurrence(admin, item_id)

    assert tap(conn, user, callbacks.SKIP, item_id, first.toordinal()).toast is None
    moved = occurrence(admin, item_id)

    assert tap(conn, user, callbacks.SKIP, item_id, first.toordinal()).toast == GONE
    assert moved > first and occurrence(admin, item_id) == moved


def test_swapping_twice_swaps_once(conn, admin, user):
    item_id = create(conn, user)
    items.add_person(conn, user, item_id, NOW, lists.add(conn, user, "person", "Ana"), "with")
    follow_up.set_turn(conn, user, item_id, NOW, 7, MON)
    day = MON.toordinal()

    assert tap(conn, user, callbacks.SWAP_TURN, item_id, day).toast == "Turno cambiado"
    assert tap(conn, user, callbacks.SWAP_TURN, item_id, day).toast == GONE
    query = "SELECT turn_anchor FROM follow_up WHERE item_id = %s"
    assert admin.execute(query, [item_id]).fetchone()[0] == MON + timedelta(days=7)


def test_keeping_starts_the_count_over(conn, admin, user):
    item_id = create(conn, user)
    snooze(conn, user, item_id)

    result = tap(conn, user, callbacks.KEEP, item_id, 1)

    assert (result.toast, result.keyboard) == ("Se mantiene", [])
    assert follow(admin, item_id)[:2] == (None, 0)


def test_an_old_keep_after_a_later_snooze_changes_nothing(conn, admin, user):
    item_id = create(conn, user)
    snooze(conn, user, item_id)
    snooze(conn, user, item_id, revision=1, choice=callbacks.SNOOZE_TOMORROW)
    before = follow(admin, item_id)

    assert tap(conn, user, callbacks.KEEP, item_id, 1).toast == GONE
    assert follow(admin, item_id) == before


@pytest.mark.parametrize("data", ["sk:{id}:0", "sk:{id}:99999999999999999999", "w:{id}:x", "x"])
def test_bad_data_is_gone(conn, user, data):
    packed = data.format(id="A" * 22)

    assert item_taps.tap(conn, user, LATER, *callbacks.unpack(packed)) == item_taps.Result(GONE)


def test_more_and_back_change_only_the_buttons(press, conn, admin, user, queue):
    item_id = create(conn, user)
    queue.send(queue.row(item_id))
    admin.execute("UPDATE sent_message SET provider_message_id = '7' WHERE user_id = %s", [user])

    calls = press(callbacks.pack(callbacks.MORE, item_id))
    assert [method for method, _ in calls] == ["answerCallbackQuery", "editMessageReplyMarkup"]
    snoozes, others = calls[1][1]["reply_markup"]["inline_keyboard"]
    assert [button["text"] for button in others] == ["Editar", "Dejar", "Volver"]

    calls = press(others[-1]["callback_data"], update_id=2)

    assert [method for method, _ in calls] == ["answerCallbackQuery", "editMessageReplyMarkup"]
    [row] = calls[1][1]["reply_markup"]["inline_keyboard"]
    assert [button["text"] for button in row] == ["✓ Hecho", "1 hora", "Mañana", "Más"]


def test_keeping_from_a_sent_question_leaves_it_without_buttons(press, conn, admin, user, queue):
    item_id = create(conn, user)
    queue.send(queue.row(item_id, "ask"))
    admin.execute("UPDATE sent_message SET provider_message_id = '7' WHERE user_id = %s", [user])

    calls = press(callbacks.pack(callbacks.KEEP, item_id, 0))

    assert [method for method, _ in calls] == ["answerCallbackQuery", "editMessageReplyMarkup"]
    assert calls[1][1]["reply_markup"] == {"inline_keyboard": []}


def test_keeping_from_the_third_snooze_question_edits_the_reminder(press, conn, admin, user, queue):
    item_id = create(conn, user)
    queue.send(queue.row(item_id))
    snooze(conn, user, item_id)

    calls = press(callbacks.pack(callbacks.KEEP, item_id, 1))

    assert [method for method, _ in calls] == ["answerCallbackQuery", "editMessageReplyMarkup", "editMessageText"]
