"""«Hecho», its undo and the question about money left, tapped on a reminder."""

from datetime import timedelta
from decimal import Decimal

import pytest

from brain import bot, callbacks, follow_up, item_taps, ledger, states
from brain.bot_api import BotApi
from brain.clock import FixedClock
from brain.telegram_channel import TelegramChannel
from conftest import USER_B, connect
from fake_bot_api import FakeBotApi
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_messages import (  # noqa: F401  `admin` and the like are fixtures
    LATER,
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

GONE, ALREADY = "Eso ya no aplica", "Ya estaba hecho"


def tap(conn, user_id, code, *parts, at=LATER):
    return item_taps.tap(conn, user_id, at, *callbacks.unpack(callbacks.pack(code, *parts)))


def done(conn, user_id, item_id, count=0, code=callbacks.DONE, revision=1):
    # The buttons about money left also name the revision of the entries they showed.
    seen = () if code == callbacks.DONE else (revision,)
    return tap(conn, user_id, code, item_id, count, *seen)


def state(admin, item_id):
    return admin.execute("SELECT state FROM item WHERE id = %s", [item_id]).fetchone()[0]


def completions(admin, item_id):
    query = "SELECT count(*) FILTER (WHERE undone_at IS NULL), count(*) FROM completion WHERE item_id = %s"
    return admin.execute(query, [item_id]).fetchone()


def entries(admin, item_id):
    query = "SELECT entry_type FROM ledger_entry WHERE item_id = %s ORDER BY entry_type"
    return [kind for (kind,) in admin.execute(query, [item_id])]


def labels(question):
    return [button["text"] for button in question[1][0]]


def money(conn, user_id, direction, amount=Decimal(50)):
    item_id = create(conn, user_id)
    ledger.set_money(conn, user_id, item_id, NOW, direction, "PEN")
    ledger.record(conn, user_id, item_id, NOW, "principal", amount, f"test:{item_id}")
    return item_id


def test_two_taps_are_one_done_and_after_an_undo_it_is_done_again(conn, admin, user):
    item_id = create(conn, user)

    assert done(conn, user, item_id).toast is None
    assert done(conn, user, item_id).toast == ALREADY
    assert completions(admin, item_id) == (1, 1)

    (completion_id,) = admin.execute("SELECT id FROM completion WHERE item_id = %s", [item_id]).fetchone()
    tap(conn, user, callbacks.UNDO_DONE, item_id, completion_id)
    assert state(admin, item_id) == "open"
    assert done(conn, user, item_id).toast == ALREADY  # the button from before the undo

    done(conn, user, item_id, count=1)
    assert completions(admin, item_id) == (1, 2)


def test_an_old_button_on_a_repeating_item_leaves_the_next_time_open(conn, admin, user):
    item_id = repeating(conn, user)
    done(conn, user, item_id)

    assert done(conn, user, item_id).toast == ALREADY
    assert (state(admin, item_id), completions(admin, item_id)) == ("open", (1, 1))


def bill(conn, user):
    item_id = create(conn, user)
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "month")
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    return item_id


def test_done_on_a_repeating_bill_asks_the_amount_and_writes_nothing(conn, admin, user):
    item_id = bill(conn, user)

    [question] = done(conn, user, item_id).asks

    assert (question.kind, question.item_id, question.seen) == ("amount", item_id, 0)
    assert question.text == "¿Cuánto fue? Foco"
    assert completions(admin, item_id) == (0, 0)


def test_the_money_buttons_on_a_repeating_bill_are_refused(conn, admin, user):
    item_id = bill(conn, user)

    assert done(conn, user, item_id, code=callbacks.DONE_PAID).toast == GONE
    assert completions(admin, item_id) == (0, 0)


def test_an_item_done_elsewhere_is_already_done_and_a_dropped_one_is_gone(conn, user):
    closed, dropped = create(conn, user), create(conn, user)
    states.done(conn, user, closed, "other:1", LATER)
    states.drop(conn, user, dropped, LATER)

    assert done(conn, user, closed, count=1).toast == ALREADY
    assert done(conn, user, dropped).toast == GONE


@pytest.mark.parametrize(
    ("direction", "buttons"),
    [
        ("owe", ["Pagado", "Me lo perdonaron", "No cerrar"]),
        ("owed", ["Pagado", "Lo perdoné", "No cerrar"]),
        ("held", ["Devolví", "No cerrar"]),
    ],
)
def test_a_balance_is_asked_about_and_nothing_is_written(conn, admin, user, direction, buttons):
    item_id = money(conn, user, direction)

    asked = done(conn, user, item_id).follow_ups[0]

    assert asked[0] == "Queda un saldo de 50 soles. ¿Qué pasó?"
    assert labels(asked) == buttons
    assert (state(admin, item_id), entries(admin, item_id)) == ("open", ["principal"])


@pytest.mark.parametrize(("code", "entry"), [("DONE_PAID", "repayment"), ("DONE_FORGIVEN", "write_off")])
def test_the_rest_is_recorded_once_and_closes(conn, admin, user, code, entry):
    item_id = money(conn, user, "owe")
    code = getattr(callbacks, code)

    assert done(conn, user, item_id, code=code).toast == "Anotado: 50 soles"
    assert done(conn, user, item_id, code=code).toast == ALREADY
    assert (state(admin, item_id), entries(admin, item_id)) == ("done", ["principal", entry])


def buttons(asked):
    return {button["text"]: button["callback_data"] for button in asked[1][0]}


@pytest.mark.parametrize(("label", "entry"), [("Pagado", "repayment"), ("Me lo perdonaron", "write_off")])
def test_the_rest_of_a_changed_balance_is_asked_again(conn, admin, user, label, entry):
    item_id = money(conn, user, "owe")
    data = buttons(done(conn, user, item_id).follow_ups[0])[label]
    ledger.record(conn, user, item_id, NOW, "repayment", Decimal(20), f"part:{item_id}")

    result = item_taps.tap(conn, user, LATER, *callbacks.unpack(data))

    assert (result.toast, result.keyboard) == ("El saldo cambió", [])
    [asked] = result.follow_ups
    assert asked[0] == "Queda un saldo de 30 soles. ¿Qué pasó?"
    assert (state(admin, item_id), entries(admin, item_id)) == ("open", ["principal", "repayment"])

    again = item_taps.tap(conn, user, LATER, *callbacks.unpack(buttons(asked)[label]))

    assert again.toast == "Anotado: 30 soles"
    assert (state(admin, item_id), entries(admin, item_id)) == ("done", sorted(["principal", "repayment", entry]))


@pytest.mark.parametrize("data", ["dp:{item}:0", "df:{item}:0"])
def test_a_money_button_without_a_revision_is_gone(conn, admin, user, data):
    item_id = money(conn, user, "owe")
    packed = callbacks.pack("", item_id)[1:]

    result = item_taps.tap(conn, user, LATER, *callbacks.unpack(data.format(item=packed)))

    assert result == item_taps.Result(GONE)
    assert (state(admin, item_id), entries(admin, item_id)) == ("open", ["principal"])


def test_paid_when_nothing_is_left_is_gone(conn, admin, user):
    # Held money does not close by its entries, so it can be open with nothing left.
    item_id = money(conn, user, "held")
    ledger.record(conn, user, item_id, NOW, "repayment", Decimal(50), f"back:{item_id}")

    assert done(conn, user, item_id, code=callbacks.DONE_PAID).toast == GONE
    assert (state(admin, item_id), entries(admin, item_id)) == ("open", ["principal", "repayment"])


def test_not_closing_writes_nothing(conn, admin, user):
    item_id = money(conn, user, "owe")

    assert tap(conn, user, callbacks.KEEP_OPEN, item_id) == item_taps.Result(keyboard=[])
    assert (state(admin, item_id), entries(admin, item_id)) == ("open", ["principal"])


def test_another_users_completion_is_not_undone(conn, admin, user):
    item_id = create(conn, user)
    done(conn, user, item_id)
    (completion_id,) = admin.execute("SELECT id FROM completion WHERE item_id = %s", [item_id]).fetchone()

    assert tap(conn, USER_B, callbacks.UNDO_DONE, item_id, completion_id).toast == GONE
    assert completions(admin, item_id) == (1, 1)


@pytest.mark.parametrize("data", ["d", "d:x:0", "du:x:y", f"d:{'A' * 22}:x", "n"])
def test_bad_data_is_gone(conn, user, data):
    assert item_taps.tap(conn, user, LATER, *callbacks.unpack(data)) == item_taps.Result(GONE)


@pytest.fixture
def press(database, sender_id):
    """Tap a button through the bot, and give back the calls it made to Telegram."""
    fake = FakeBotApi()
    with fake.client() as client:
        clock = FixedClock(LATER + timedelta(minutes=1))
        api = BotApi("123:invented-token", client)
        chat = TelegramChannel(api, lambda: connect(database, "app"), 10)
        config = bot.Config(long_poll_seconds=30, update_tries=3, send_timeout_seconds=10)
        listener = bot.Bot(api, lambda: connect(database, "app"), clock, chat, {}, config, bot.ChatHandlers(clock, {}))

        def press(data, update_id=1):
            message = {"message_id": 7, "chat": {"id": sender_id, "type": "private"}}
            callback = {"id": "cb", "from": {"id": sender_id}, "message": message, "data": data}
            fake.updates = [{"update_id": update_id, "callback_query": callback}]
            fake.calls.clear()
            listener.poll_once(update_id)
            return [call for call in fake.calls if call[0] != "getUpdates"]

        yield press
        listener.close()


def test_after_done_the_reminder_offers_the_undo(press, conn, admin, user, queue):
    item_id = create(conn, user)
    queue.send(queue.row(item_id))
    admin.execute("UPDATE sent_message SET provider_message_id = '7' WHERE user_id = %s", [user])

    calls = press(callbacks.pack(callbacks.DONE, item_id, 0))

    assert [method for method, _ in calls] == ["answerCallbackQuery", "editMessageText"]
    [button] = calls[1][1]["reply_markup"]["inline_keyboard"][0]
    assert button["text"] == "Deshacer"

    calls = press(button["callback_data"], update_id=2)
    assert calls[1][1]["reply_markup"]["inline_keyboard"][0][0]["text"] == "✓ Hecho"
    assert state(admin, item_id) == "open"


def test_the_money_question_is_sent_and_its_buttons_are_taken_off(press, conn, user):
    item_id = money(conn, user, "owe")

    [_, (method, question)] = press(callbacks.pack(callbacks.DONE, item_id, 0))
    assert method == "sendMessage"
    paid = question["reply_markup"]["inline_keyboard"][0][0]["callback_data"]

    calls = press(paid, update_id=2)

    assert calls[0][1]["text"] == "Anotado: 50 soles"
    assert calls[1] == (
        "editMessageReplyMarkup",
        {"chat_id": question["chat_id"], "message_id": 7, "reply_markup": {"inline_keyboard": []}},
    )


OTHER = "Otro monto"


def usual_bill(conn, user, amount=80):
    item_id = bill(conn, user)
    ledger.set_usual_amount(conn, user, item_id, NOW, Decimal(amount))
    return item_id


def asked_usual(conn, user_id, item_id, count=0):
    """✓ on the bill, and the two buttons of what it says."""
    out = done(conn, user_id, item_id, count)
    [(text, [row])] = out.notices
    assert (text, out.asks) == ("¿Cuánto fue? Foco", ())
    return {button["text"]: button["callback_data"] for button in row}


def tap_sent(conn, user_id, data, sent_at=LATER):
    return item_taps.tap(conn, user_id, LATER, *callbacks.unpack(data), sent_at=sent_at)


def payments(admin, item_id):
    """The amounts of the payments not reversed."""
    query = (
        "SELECT e.amount FROM ledger_entry AS e WHERE e.item_id = %s AND e.entry_type = 'occurrence_payment'"
        " AND NOT EXISTS (SELECT FROM ledger_entry AS r WHERE r.reverses_entry_id = e.id)"
    )
    return [amount for (amount,) in admin.execute(query, [item_id])]


def undo_of(out):
    [(text, [[button]])] = out.notices
    assert button["text"] == "Deshacer"
    return text, button["callback_data"]


def test_the_usual_amount_is_one_tap_and_a_double_tap_pays_once(conn, admin, user):
    item_id = usual_bill(conn, user)
    buttons = asked_usual(conn, user, item_id)
    assert list(buttons) == ["80 soles", OTHER]
    assert completions(admin, item_id) == (0, 0)

    out = tap_sent(conn, user, buttons["80 soles"])
    again = tap_sent(conn, user, buttons["80 soles"])

    assert (undo_of(out)[0], out.keyboard, out.redraw) == ("Anotado: 80 soles", [], item_id)
    assert (again.toast, again.notices, again.keyboard) == (ALREADY, (), [])
    assert (payments(admin, item_id), completions(admin, item_id)) == ([Decimal(80)], (1, 1))


def test_another_amount_is_asked_in_words(conn, admin, user):
    item_id = usual_bill(conn, user)

    out = tap_sent(conn, user, asked_usual(conn, user, item_id)[OTHER])

    [question] = out.asks
    assert (question.kind, question.item_id, question.seen) == ("amount", item_id, 0)
    assert (out.keyboard, completions(admin, item_id)) == ([], (0, 0))


def test_it_is_paid_again_after_an_undo(conn, admin, user):
    item_id = usual_bill(conn, user)
    old = asked_usual(conn, user, item_id)["80 soles"]
    _, undo = undo_of(tap_sent(conn, user, old))
    tap_sent(conn, user, undo)
    assert payments(admin, item_id) == []
    assert tap_sent(conn, user, old).toast == ALREADY

    tap_sent(conn, user, asked_usual(conn, user, item_id, count=1)["80 soles"])

    assert (payments(admin, item_id), completions(admin, item_id)) == ([Decimal(80)], (1, 2))


@pytest.mark.parametrize("label", ["80 soles", OTHER])
def test_a_payment_made_meanwhile_is_not_made_again(conn, admin, user, label):
    item_id = usual_bill(conn, user)
    data = asked_usual(conn, user, item_id)[label]
    ledger.record(conn, user, item_id, LATER, "occurrence_payment", Decimal(30), "paid:elsewhere")

    out = tap_sent(conn, user, data)

    assert (out.toast, out.asks, payments(admin, item_id)) == (ALREADY, (), [Decimal(30)])


@pytest.mark.parametrize("label", ["80 soles", OTHER])
@pytest.mark.parametrize("change", ["skipped", "dropped", "no date"])
def test_the_buttons_of_a_time_that_is_over_are_gone(conn, admin, user, label, change):
    item_id = usual_bill(conn, user)
    data = asked_usual(conn, user, item_id)[label]
    if change == "skipped":
        admin.execute("UPDATE follow_up SET skipped_at = %s WHERE item_id = %s", [LATER, item_id])
    elif change == "dropped":
        states.drop(conn, user, item_id, LATER)

    out = tap_sent(conn, user, data, sent_at=None if change == "no date" else LATER)

    assert (out.toast, out.asks, payments(admin, item_id)) == (GONE, (), [])


def test_the_button_records_what_it_shows(conn, admin, user):
    item_id = usual_bill(conn, user)
    data = asked_usual(conn, user, item_id)["80 soles"]
    ledger.set_usual_amount(conn, user, item_id, NOW, Decimal(95))

    tap_sent(conn, user, data)

    assert payments(admin, item_id) == [Decimal(80)]


def test_a_button_in_the_old_currency_writes_nothing(conn, admin, user):
    item_id = usual_bill(conn, user)
    data = asked_usual(conn, user, item_id)["80 soles"]
    ledger.set_money(conn, user, item_id, NOW, "owe", "USD")

    out = tap_sent(conn, user, data)

    assert (out.toast, payments(admin, item_id)) == (GONE, [])
