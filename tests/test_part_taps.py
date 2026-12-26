"""A tap on a part of a reply: what it writes, what the message then says, and what a refusal answers."""

import uuid

import pytest

from brain import bot, callbacks, ledger, lists, replies
from brain.bot_api import BotApi
from brain.clock import FixedClock
from conftest import connect
from fake_bot_api import FakeBotApi
from seed import SEEDS
from test_bot_messages import written
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_delivery_due import EVENING, admin, conn, user  # noqa: F401  fixtures
from test_replies import AT, EXAMPLE, all_labels, send  # noqa: F401  `send` is a fixture

GONE = "Eso ya no aplica"


@pytest.fixture
def tap(conn, user):
    def tap(keyboard, label, by=user):
        [button] = [each for row in keyboard for each in row if each["text"] == label]
        return replies.tap(conn, by, AT, *callbacks.unpack(button["callback_data"]))

    return tap


def title(admin, user):
    [(value,)] = admin.execute("SELECT title FROM item WHERE user_id = %s", [user])
    return value


def entries(admin, user):
    query = "SELECT amount, currency FROM ledger_entry WHERE user_id = %s ORDER BY amount, currency"
    return [(int(amount), currency) for amount, currency in admin.execute(query, [user])]


def part_status(admin, user, kind):
    query = "SELECT status FROM capture_part WHERE user_id = %s AND kind = %s"
    return [status for (status,) in admin.execute(query, [user, kind])]


def test_removing_a_date_gives_the_title_its_words_back(send, tap, admin, user):
    _, (_, keyboard), _ = send(EXAMPLE)

    tapped = tap(keyboard, "✕ Fecha")

    assert "antes del viernes" in title(admin, user)
    text, after = tapped.edit
    assert "📅" not in text
    assert "✕ Fecha" not in all_labels(after)
    assert tapped.toast is None


def test_confirming_an_amount_writes_one_entry_however_often(send, tap, admin, user):
    _, (_, keyboard), _ = send(EXAMPLE)

    first = tap(keyboard, "Confirmar monto")
    again = tap(keyboard, "Confirmar monto")

    assert entries(admin, user) == [(120, "PEN")]
    assert first.edit == again.edit
    assert first.edit[0].endswith("💰 120 soles (debo)")
    assert (again.toast, again.notice) == (None, None)


def test_changing_the_currency_offers_them_first(send, tap, admin, user):
    _, (text, keyboard), _ = send(EXAMPLE)

    asked = tap(keyboard, "Cambiar moneda")

    assert entries(admin, user) == []
    assert asked.edit[0] == text
    assert all_labels(asked.edit[1]) == ["Soles", "Dólares", "Volver"]

    tap(asked.edit[1], "Dólares")

    assert entries(admin, user) == [(120, "USD")]


def test_volver_brings_the_buttons_back_and_writes_nothing(send, tap, conn, admin, user):
    _, (text, keyboard), _ = send(EXAMPLE)
    asked = tap(keyboard, "Cambiar moneda")
    [button] = asked.edit[1][-1]
    callback = {"data": button["callback_data"], "message": {"message_id": 1, "chat": {"id": 5}}}

    out = bot.ChatHandlers(FixedClock(AT), {}).tap(conn, user, callback)

    [call] = out.calls
    assert call.method == "editMessageText"
    assert (call.params["text"], call.params["reply_markup"]["inline_keyboard"]) == (text, keyboard)
    assert out.toast is None
    assert entries(admin, user) == []


def test_volver_of_an_unknown_part_is_gone(conn, user):
    data = callbacks.pack(callbacks.REDRAW_REPLY, uuid.uuid4())

    tapped = replies.tap(conn, user, AT, *callbacks.unpack(data))

    assert (tapped.toast, tapped.edit) == (GONE, None)


def test_the_other_time_is_a_target_not_a_toggle(send, tap, admin, user):
    _, (_, keyboard), _ = send("llamar a mamá a las 7")

    swapped = tap(keyboard, "Era 07:00")
    again = tap(keyboard, "Era 07:00")

    assert swapped.edit == again.edit
    assert "07:00" in swapped.edit[0]
    back = tap(swapped.edit[1], "Era 19:00")
    assert "19:00" in back.edit[0]


def owing(send, tap, conn, user):
    lists.add(conn, user, "person", "Ana")
    _, (_, keyboard), _ = send("le debo 500 soles a Ana")
    tap(keyboard, "Confirmar monto")


def test_a_payment_that_settles_the_item_says_so(send, tap, conn, admin, user):
    owing(send, tap, conn, user)
    _, (_, keyboard), _ = send("le pagué 500 a Ana")
    [label] = all_labels(keyboard)

    tapped = tap(keyboard, label)
    again = tap(keyboard, label)

    said, buttons = tapped.notice
    assert said.startswith("Con ese pago queda cerrado: ")
    [(code, _)] = [callbacks.unpack(button["callback_data"]) for row in buttons for button in row]
    assert code == callbacks.UNDO_DONE
    assert again.notice == tapped.notice  # a send that failed is made good
    assert sorted(entries(admin, user)) == [(500, "PEN"), (500, "PEN")]


def above(send, tap, conn, user, amount=600):
    """A confirmed debt of 500 and a payment above it, tapped: the offer."""
    owing(send, tap, conn, user)
    _, (_, keyboard), _ = send(f"le pagué {amount} a Ana")
    [label] = all_labels(keyboard)
    return keyboard, tap(keyboard, label)


REST, RAISE, SKIP = "Anotar solo 500 soles", "Subir la deuda y anotar 600 soles", "No anotar"


def add_entry(conn, admin, user, entry_type, amount, key):
    [(item_id,)] = admin.execute("SELECT item_id FROM money WHERE user_id = %s", [user]).fetchall()
    ledger.record(conn, user, item_id, AT, entry_type, amount, key)
    return item_id


def test_a_payment_above_the_balance_offers_the_rest_or_a_raise(send, tap, conn, admin, user):
    _, tapped = above(send, tap, conn, user)

    text, keyboard = tapped.edit
    assert text.endswith("Solo queda 500 soles. ¿Qué hago?")
    assert all_labels(keyboard) == [REST, RAISE, SKIP]
    assert (tapped.toast, entries(admin, user)) == (None, [(500, "PEN")])
    assert part_status(admin, user, "payment") == ["offered"]


@pytest.mark.parametrize(
    "label, written",
    [(REST, [(500, "PEN"), (500, "PEN")]), (RAISE, [(100, "PEN"), (500, "PEN"), (600, "PEN")])],
    ids=["rest", "raise"],
)
def test_each_choice_confirms_the_part_once(send, tap, conn, admin, user, label, written):
    keyboard, tapped = above(send, tap, conn, user)

    done = tap(tapped.edit[1], label)
    again = tap(tapped.edit[1], label)
    confirm = tap(keyboard, all_labels(keyboard)[0])

    assert entries(admin, user) == written
    assert part_status(admin, user, "payment") == ["confirmed"]
    assert done.notice[0].startswith("Con ese pago queda cerrado: ")
    assert (again.notice, again.toast, confirm.toast) == (done.notice, None, None)


def test_not_recording_redraws_the_reply(send, tap, conn, admin, user):
    keyboard, tapped = above(send, tap, conn, user)

    skipped = tap(tapped.edit[1], SKIP)

    assert skipped.edit[1] == keyboard
    assert entries(admin, user) == [(500, "PEN")]


def test_a_balance_changed_since_the_offer_is_offered_again(send, tap, conn, admin, user):
    _, tapped = above(send, tap, conn, user)
    add_entry(conn, admin, user, "repayment", 100, "paid:1")

    again = tap(tapped.edit[1], REST)

    assert again.toast == "El saldo cambió"
    assert all_labels(again.edit[1]) == ["Anotar solo 400 soles", RAISE, SKIP]
    assert entries(admin, user) == [(100, "PEN"), (500, "PEN")]


def test_a_payment_that_fits_since_the_offer_brings_confirm_back(send, tap, conn, admin, user):
    keyboard, tapped = above(send, tap, conn, user)
    add_entry(conn, admin, user, "adjustment_up", 200, "raise:1")

    again = tap(tapped.edit[1], RAISE)

    assert (again.toast, again.edit[1]) == ("El saldo cambió", keyboard)
    assert entries(admin, user) == [(200, "PEN"), (500, "PEN")]


def test_an_amount_missing_since_the_offer_says_it_is_unknown(send, tap, conn, admin, user):
    keyboard, tapped = above(send, tap, conn, user)
    [(item_id,)] = admin.execute("SELECT item_id FROM money WHERE user_id = %s", [user]).fetchall()
    [first] = ledger.history(conn, user, item_id)
    ledger.reverse(conn, user, first.id, AT, "reversed:1")

    stale = tap(tapped.edit[1], RAISE)
    fresh = tap(keyboard, all_labels(keyboard)[0])

    missing = "No sé cuánto es. Anota primero el monto"
    assert (stale.toast, fresh.toast) == (missing, missing)
    assert all_labels(stale.edit[1]) == all_labels(keyboard)


def test_an_item_closed_since_the_offer_takes_no_choice(send, tap, conn, admin, user):
    _, tapped = above(send, tap, conn, user)
    add_entry(conn, admin, user, "repayment", 500, "paid:1")

    late = tap(tapped.edit[1], RAISE)

    assert (late.toast, entries(admin, user)) == (GONE, [(500, "PEN"), (500, "PEN")])


def test_the_choices_are_of_the_item_picked(send, tap, conn, admin, user):
    owing(send, tap, conn, user)
    _, (_, second), _ = send("le debo 50 soles a Ana por la cena")
    tap(second, "Confirmar monto")
    admin.execute(
        "UPDATE item SET title = 'la cena'"
        " WHERE id = (SELECT item_id FROM ledger_entry WHERE user_id = %s AND amount = 50)",
        [user],
    )
    _, (_, keyboard), _ = send("le pagué 600 a Ana")
    offered = all_labels(keyboard)
    assert len(offered) == 2
    [small] = [label for label in offered if label == "la cena"]

    tapped = tap(keyboard, small)
    tap(tapped.edit[1], "Anotar solo 50 soles")

    assert entries(admin, user) == [(50, "PEN"), (50, "PEN"), (500, "PEN")]


def test_a_day_off_is_removed(send, tap, admin, user):
    _, (_, keyboard), _ = send("hoy no trabajo")

    tapped = tap(keyboard, "✕ Día libre")

    assert tapped.edit == ("Quitado", [])
    assert admin.execute("SELECT count(*) FROM day_change WHERE user_id = %s", [user]).fetchone() == (0,)


def test_a_refused_tap_leaves_the_part_offered(send, conn, admin, user):
    lists.add(conn, user, "person", "Ana")
    lists.add(conn, user, "person", "Ana María", ["Ana"])
    result, _, _ = send("comprar un regalo para Ana")
    [part] = [each for each in result.parts if each.kind == "person"]
    stranger = callbacks.pack(callbacks.CHOOSE_PART, part.id, uuid.uuid4())

    tapped = replies.tap(conn, user, AT, *callbacks.unpack(stranger))

    assert tapped.toast == GONE
    assert "Ana María" in all_labels(tapped.edit[1])
    assert part_status(admin, user, "person") == ["offered"]


def test_several_people_of_one_name_are_picked_from(send, tap, conn, admin, user):
    _, (_, keyboard), _ = send("comprar un regalo para Carla")
    for name in ("Carla Ruiz", "Carla Díaz"):
        lists.add(conn, user, "person", name, ["Carla"])

    asked = tap(keyboard, "Agregar Carla")

    assert sorted(all_labels(asked.edit[1])) == ["Carla Díaz", "Carla Ruiz"]
    tap(asked.edit[1], "Carla Ruiz")
    assert part_status(admin, user, "new_person") == ["confirmed"]


def test_another_users_part_is_gone(send, tap, conn, admin, user):
    _, (_, keyboard), _ = send(EXAMPLE)
    other = uuid.uuid4()
    SEEDS["app_user"](admin, other)

    tapped = tap(keyboard, "Confirmar monto", by=other)

    assert (tapped.toast, tapped.edit, tapped.notice) == (GONE, None, None)
    assert entries(admin, user) == []


@pytest.mark.parametrize("data", ["pr:junk", "pr", "pc:junk:1", f"pr:{'A' * 22}"])
def test_bad_data_is_gone(conn, user, data):
    tapped = replies.tap(conn, user, AT, *callbacks.unpack(data))

    assert (tapped.toast, tapped.edit) == (GONE, None)


def test_the_bot_answers_the_tap_and_edits_the_message(database, admin, user, sender_id):
    fake = FakeBotApi()
    fake.updates = [written(sender_id, "pagar la luz antes de mañana")]
    with fake.client() as client:
        clock = FixedClock(EVENING)
        config = bot.Config(long_poll_seconds=30, update_tries=3, send_timeout_seconds=10)
        listener = bot.Bot(
            BotApi("123:invented-token", client),
            lambda: connect(database, "app"),
            clock,
            None,
            {},
            config,
            bot.ChatHandlers(clock, {}),
        )
        listener.poll_once(0)
        [(_, sent)] = [call for call in fake.calls if call[0] == "sendMessage"]
        data = sent["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        chat = {"id": sender_id, "type": "private"}
        callback = {"id": "cb", "from": {"id": sender_id}, "message": {"message_id": 1, "chat": chat}, "data": data}
        fake.updates = [{"update_id": 2, "callback_query": callback}]
        listener.poll_once(2)
        listener.close()

    [(_, edited)] = [call for call in fake.calls if call[0] == "editMessageText"]
    assert (edited["chat_id"], edited["message_id"]) == (sender_id, 1)
    assert "📅" not in edited["text"]
    assert [method for method, _ in fake.calls].count("answerCallbackQuery") == 1


def test_a_payment_of_no_debt_is_recorded_as_paid(send, tap, conn, admin, user):
    lists.add(conn, user, "person", "Ana")

    _, (text, keyboard), _ = send("le pagué 200 a Ana")

    assert "No tengo una deuda abierta con Ana" in text
    assert "sin confirmar" not in text
    assert "✕ Dinero" in all_labels(keyboard)
    tapped = tap(keyboard, "Anotar como pagado")
    again = tap(keyboard, "Anotar como pagado")

    said, buttons = tapped.notice
    assert said.startswith("Con ese pago queda cerrado: ")
    assert all_labels(buttons) == ["Deshacer"]
    assert "💰 pago de 200 soles" in tapped.edit[0]
    assert "Anotar como pagado" not in all_labels(tapped.edit[1])
    assert again.notice == tapped.notice
    assert entries(admin, user) == [(200, "PEN"), (200, "PEN")]


def test_the_payment_offer_of_a_new_person_leaves_no_offer_to_add_them(send, tap, admin, user):
    _, (_, keyboard), _ = send("le pagué 200 a Carla")

    tapped = tap(keyboard, "Anotar como pagado")

    assert "sin agregar" not in tapped.edit[0]
    assert "Agregar Carla" not in all_labels(tapped.edit[1])


def test_a_payment_offer_asks_which_of_two_people(send, tap, conn, admin, user):
    for name in ("Carla Ruiz", "Carla Díaz"):
        lists.add(conn, user, "person", name, ["Carla"])
    _, (_, keyboard), _ = send("le pagué 200 a Carla")

    asked = tap(keyboard, "Anotar como pagado")

    assert sorted(all_labels(asked.edit[1])) == ["Carla Díaz", "Carla Ruiz"]
    assert entries(admin, user) == []
    done = tap(asked.edit[1], "Carla Ruiz")
    assert done.notice[0].startswith("Con ese pago queda cerrado: ")
    assert part_status(admin, user, "payment_new") == ["confirmed"]


def test_the_payment_offer_is_removed_with_its_button(send, tap, admin, user):
    _, (_, keyboard), _ = send("le pagué 200 a Ana")

    tapped = tap(keyboard, "✕ Dinero")

    assert "deuda" not in tapped.edit[0]
    assert "Anotar como pagado" not in all_labels(tapped.edit[1])
    assert entries(admin, user) == []
