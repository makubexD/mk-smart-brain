"""The ticks of the morning check and their undo."""

import uuid
from datetime import timedelta
from decimal import Decimal

from brain import callbacks, follow_up, item_taps, layout, ledger, line_facts, states
from brain.calendar_store import zone_of
from brain.channel import Line, Message
from brain.db.session import as_user
from conftest import USER_B
from test_line_facts import TODAY_NOON, TUE, check_row, daily
from test_messages import (  # noqa: F401  `admin` and the like are fixtures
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
from test_tap_done import ALREADY, GONE, entries, money, state

YESTERDAY = MON


def keyboard(conn, user_id, row, *item_ids):
    """The buttons of a check as the sender draws them."""
    lines = tuple(Line(each, row, "check", "Foco", "live", None, 1, (), ()) for each in item_ids)
    message = Message("check", lines, False)
    with as_user(conn, user_id):
        facts, tick_counts = line_facts.facts(conn, user_id, message)
        return layout.render(message, facts, tick_counts, zone_of(conn, user_id))[1]


def press(conn, user_id, shown, index=0, data=None):
    data = data or shown[index][0]["callback_data"]
    return item_taps.tap(conn, user_id, TODAY_NOON, *callbacks.unpack(data), "1", shown)


def labels(result):
    return [row[0]["text"] for row in result.keyboard]


def done_days(admin, item_id):
    query = "SELECT done_on FROM completion WHERE item_id = %s AND undone_at IS NULL ORDER BY done_on"
    return [day for (day,) in admin.execute(query, [item_id])]


def test_a_tick_then_todays_done_are_two_days(conn, admin, user):
    item_id = daily(conn, user)
    shown = keyboard(conn, user, check_row(admin, user), item_id)

    assert labels(press(conn, user, shown)) == ["Deshacer: Foco"]
    states.done(conn, user, item_id, "other:1", TODAY_NOON)

    assert done_days(admin, item_id) == [YESTERDAY, TUE]


def test_todays_done_then_a_tick_are_two_days(conn, admin, user):
    item_id = daily(conn, user)
    shown = keyboard(conn, user, check_row(admin, user), item_id)
    states.done(conn, user, item_id, "other:2", TODAY_NOON)

    assert press(conn, user, shown).toast is None
    assert done_days(admin, item_id) == [YESTERDAY, TUE]


def test_the_same_tick_twice_is_one(conn, admin, user):
    item_id = daily(conn, user)
    shown = keyboard(conn, user, check_row(admin, user), item_id)
    press(conn, user, shown)

    assert press(conn, user, shown).toast == ALREADY
    assert done_days(admin, item_id) == [YESTERDAY]


def test_a_tick_after_the_date_moved_writes_nothing(conn, admin, user):
    one_off, series, other = (create(conn, user, on=MON) for _ in range(3))
    follow_up.set_repeat(conn, user, series, NOW, 1, "week", repeat_from="done")
    shown = keyboard(conn, user, check_row(admin, user), one_off, series, other)
    follow_up.reschedule(conn, user, one_off, TODAY_NOON, TUE + timedelta(days=3))
    follow_up.reschedule(conn, user, series, TODAY_NOON, TUE + timedelta(days=3))

    first = press(conn, user, shown, 0)
    assert (first.toast, press(conn, user, shown, 1).toast) == (GONE, GONE)
    after = press(conn, user, first.keyboard, 2)
    again = press(conn, user, after.keyboard, 0)

    assert again.toast == GONE
    assert (done_days(admin, one_off), done_days(admin, series)) == ([], [])


def test_an_item_with_no_date_is_ticked(conn, admin, user):
    item_id = create(conn, user)
    admin.execute("DELETE FROM item_date WHERE item_id = %s", [item_id])
    shown = keyboard(conn, user, check_row(admin, user), item_id)

    press(conn, user, shown)

    assert (state(admin, item_id), done_days(admin, item_id)) == ("done", [YESTERDAY])


def test_a_tick_on_money_asks_and_its_undo_reverses_the_payment(conn, admin, user):
    item_id = money(conn, user, "owe")
    shown = keyboard(conn, user, check_row(admin, user), item_id)
    asked = press(conn, user, shown)
    [(_, [row])] = asked.follow_ups
    assert labels(asked) == ["☐ Foco"]

    paid = press(conn, user, shown, data=row[0]["callback_data"])
    assert paid.toast == "Anotado: 50 soles"
    assert (state(admin, item_id), done_days(admin, item_id)) == ("done", [YESTERDAY])

    ticked = press(conn, user, shown)
    assert (ticked.toast, labels(ticked)) == (ALREADY, ["Deshacer: Foco"])
    press(conn, user, ticked.keyboard)

    assert state(admin, item_id) == "open"
    assert entries(admin, item_id) == ["principal", "repayment", "reversal"]
    assert ledger.balance(conn, user, item_id).outstanding == Decimal(50)


def test_the_rest_of_a_tick_whose_balance_changed_is_asked_again(conn, admin, user):
    item_id = money(conn, user, "owe")
    shown = keyboard(conn, user, check_row(admin, user), item_id)
    [(_, [row])] = press(conn, user, shown).follow_ups
    ledger.record(conn, user, item_id, NOW, "repayment", Decimal(20), f"part:{item_id}")

    changed = press(conn, user, shown, data=row[0]["callback_data"])

    assert changed.toast == "El saldo cambió"
    [(text, [again])] = changed.follow_ups
    assert text == "Queda un saldo de 30 soles. ¿Qué pasó?"
    assert entries(admin, item_id) == ["principal", "repayment"]

    paid = press(conn, user, shown, data=again[0]["callback_data"])

    assert paid.toast == "Anotado: 30 soles"
    assert (state(admin, item_id), done_days(admin, item_id)) == ("done", [YESTERDAY])


def test_two_ticks_from_the_first_keyboard_stay_ticked(conn, admin, user):
    first, second = create(conn, user, on=MON), create(conn, user, on=MON)
    shown = keyboard(conn, user, check_row(admin, user), first, second)

    press(conn, user, shown, 0)

    assert labels(press(conn, user, shown, 1)) == ["Deshacer: Foco", "Deshacer: Foco"]


def test_an_undone_tick_is_ticked_again(conn, admin, user):
    item_id = create(conn, user, on=MON)
    shown = keyboard(conn, user, check_row(admin, user), item_id)
    ticked = press(conn, user, shown)

    undone = press(conn, user, ticked.keyboard)
    assert labels(undone) == ["☐ Foco"]
    assert press(conn, user, ticked.keyboard).toast == GONE

    press(conn, user, undone.keyboard)
    assert (state(admin, item_id), done_days(admin, item_id)) == ("done", [YESTERDAY])


def test_another_users_check_writes_nothing(conn, admin, user):
    item_id = create(conn, user, on=MON)
    row = check_row(admin, user)
    data = keyboard(conn, user, row, item_id)[0][0]["callback_data"]

    assert item_taps.tap(conn, USER_B, TODAY_NOON, *callbacks.unpack(data)).toast == GONE
    other_row = uuid.uuid4()
    data = callbacks.pack(callbacks.TICK, other_row, item_id, 0, MON.toordinal())
    assert item_taps.tap(conn, user, TODAY_NOON, *callbacks.unpack(data)).toast == GONE
    assert done_days(admin, item_id) == []


def test_a_tap_on_a_message_with_no_buttons_only_answers(conn, admin, user):
    item_id = create(conn, user, on=MON)
    data = keyboard(conn, user, check_row(admin, user), item_id)[0][0]["callback_data"]

    assert item_taps.tap(conn, user, TODAY_NOON, *callbacks.unpack(data)).keyboard is None
