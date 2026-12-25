"""The buttons of an item's view: what they do, and the view drawn again (spec-telegram.md section 5)."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest

from brain import bot, callbacks, follow_up, items, ledger, lists, settings, states
from brain.clock import FixedClock
from brain.screens import PAGE_SIZE_KEY
from seed import SEEDS
from test_messages import LATER, NOW, admin, conn, create, no_holidays, queue, user  # noqa: F401  fixtures

GONE, ALREADY = "Eso ya no aplica", "Ya estaba hecho"
DONE, DROP, UNDO, BACK, NOT_CLOSE = "✓ Hecho", "Dejar", "Deshacer", "‹ Volver", "No cerrar"
PLACE = ["p", "", "", "1"]


class View:
    """An item's view as the chat has it: the latest text and buttons."""

    def __init__(self, conn, user_id, item_id, place):
        self._conn, self._user_id, self.item_id = conn, user_id, item_id
        self._handlers = bot.ChatHandlers(FixedClock(LATER), {})
        self.text, self.keyboard = "", []
        self.send(callbacks.pack(callbacks.VIEW, item_id, *place))

    def send(self, data):
        message = {"message_id": 7, "chat": {"id": 5}, "reply_markup": {"inline_keyboard": self.keyboard}}
        out = self._handlers.tap(self._conn, self._user_id, {"data": data, "message": message})
        for call in out.calls:
            if call.method == "editMessageText":
                self.text = call.params["text"]
                self.keyboard = call.params["reply_markup"]["inline_keyboard"]
        return out

    def data(self, label):
        [found] = [b["callback_data"] for row in self.keyboard for b in row if b["text"] == label]
        return found

    def press(self, label):
        return self.send(self.data(label))

    @property
    def labels(self):
        return [[button["text"] for button in row] for row in self.keyboard]


@pytest.fixture
def open_view(conn, user):
    return lambda item_id, place=PLACE: View(conn, user, item_id, place)


def money(conn, user_id, direction, amount=50):
    item_id = create(conn, user_id)
    ledger.set_money(conn, user_id, item_id, NOW, direction, "PEN")
    ledger.record(conn, user_id, item_id, NOW, "principal", Decimal(amount), f"principal:{item_id}")
    return item_id


def state(admin, item_id):
    return admin.execute("SELECT state FROM item WHERE id = %s", [item_id]).fetchone()[0]


def standing(admin, item_id):
    query = "SELECT count(*) FROM completion WHERE item_id = %s AND undone_at IS NULL"
    return admin.execute(query, [item_id]).fetchone()[0]


def entries(admin, item_id):
    query = "SELECT entry_type FROM ledger_entry WHERE item_id = %s ORDER BY entry_type"
    return [entry for (entry,) in admin.execute(query, [item_id])]


def day_of(admin, item_id):
    return admin.execute("SELECT first_day FROM item_date WHERE item_id = %s", [item_id]).fetchone()[0]


def test_done_and_undo_draw_the_view_again(open_view, conn, admin, user):
    view = open_view(create(conn, user))
    assert view.labels == [[DONE, DROP], [BACK]]

    out = view.press(DONE)

    assert (state(admin, view.item_id), out.toast, out.redraw) == ("done", None, True)
    assert view.labels == [[UNDO], [BACK]]
    assert "Hecho el" in view.text

    view.press(UNDO)

    assert (state(admin, view.item_id), view.labels) == ("open", [[DONE, DROP], [BACK]])


def test_a_double_tap_has_one_effect(open_view, conn, admin, user):
    view = open_view(create(conn, user))
    data = view.data(DONE)
    view.send(data)

    out = view.send(data)

    assert (out.toast, out.calls, standing(admin, view.item_id)) == (GONE, (), 1)


def test_done_on_a_repeating_item_moves_it_and_undoes(open_view, conn, admin, user):
    item_id = create(conn, user)
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "week")
    before = day_of(admin, item_id)
    view = open_view(item_id)
    first_text, data = view.text, view.data(DONE)

    view.send(data)

    assert (state(admin, item_id), day_of(admin, item_id)) == ("open", before + timedelta(days=7))
    assert view.labels == [[DONE, DROP], [UNDO], [BACK]]
    assert view.text != first_text

    # The first button again, as a double tap sends it: the view keeps its «Deshacer».
    out = view.send(data)
    assert (out.toast, out.calls, standing(admin, item_id)) == (ALREADY, (), 1)

    view.press(UNDO)

    assert (day_of(admin, item_id), standing(admin, item_id), view.text) == (before, 0, first_text)


def test_a_repeating_bill_asks_the_amount(open_view, conn, admin, user):
    item_id = create(conn, user)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "month")
    view = open_view(item_id)

    out = view.press(DONE)

    [question] = out.asks
    assert (question.kind, question.item_id, question.seen, out.calls) == ("amount", item_id, 0, ())
    assert standing(admin, item_id) == 0


def test_drop_and_undo_draw_the_view_again(open_view, conn, admin, user):
    view = open_view(create(conn, user))

    view.press(DROP)

    assert (state(admin, view.item_id), view.labels) == ("dropped", [[UNDO], [BACK]])
    view.press(UNDO)
    assert (state(admin, view.item_id), view.labels) == ("open", [[DONE, DROP], [BACK]])


def test_dropping_an_awaited_item_says_so(open_view, conn, user):
    awaited = items.create(conn, user, NOW, "Cobrar").item_id
    waiter = items.create(conn, user, NOW, "Pagar").item_id
    follow_up.set_wait(conn, user, waiter, NOW, awaited)
    view = open_view(awaited)

    out = view.press(DROP)

    said = [call.params["text"] for call in out.calls if call.method == "sendMessage"]
    assert said == ["Ya no esperan a «Cobrar»: Pagar"]


CHOICES = [
    ("owe", DONE, ["Pagado", "Me lo perdonaron"]),
    ("owed", DONE, ["Pagado", "Lo perdoné"]),
    ("held", DONE, ["Devolví"]),
    ("owe", DROP, ["Dejar y mantener saldo", "Me lo perdonaron"]),
    ("owed", DROP, ["Dejar y mantener saldo", "Lo perdoné"]),
    ("held", DROP, ["Dejar y mantener saldo"]),
]


@pytest.mark.parametrize(("direction", "action", "choices"), CHOICES)
def test_money_left_is_asked_about_on_the_view(open_view, conn, admin, user, direction, action, choices):
    view = open_view(money(conn, user, direction))
    before = view.text

    view.press(action)

    assert view.text == "Foco\nQueda un saldo de 50 soles. ¿Qué pasó?"
    assert view.labels == [[*choices, NOT_CLOSE]]
    assert (state(admin, view.item_id), entries(admin, view.item_id)) == ("open", ["principal"])

    view.press(NOT_CLOSE)

    assert (view.text, state(admin, view.item_id), entries(admin, view.item_id)) == (before, "open", ["principal"])


@pytest.mark.parametrize(
    ("action", "choice", "final", "added"),
    [
        (DONE, "Pagado", "done", ["repayment"]),
        (DONE, "Me lo perdonaron", "done", ["write_off"]),
        # Forgiving what is left settles it, so the ledger closes the item as done.
        (DROP, "Me lo perdonaron", "done", ["write_off"]),
        (DROP, "Dejar y mantener saldo", "dropped", []),
    ],
)
def test_each_money_choice_closes_the_item(open_view, conn, admin, user, action, choice, final, added):
    view = open_view(money(conn, user, "owe"))
    view.press(action)

    view.press(choice)

    assert state(admin, view.item_id) == final
    assert entries(admin, view.item_id) == sorted(["principal", *added])
    assert view.labels == [[UNDO], [BACK]]


def test_an_advance_closes_without_asking(open_view, conn, admin, user):
    view = open_view(money(conn, user, "advance"))

    view.press(DONE)

    assert state(admin, view.item_id) == "done"


@pytest.mark.parametrize("action", [callbacks.DONE, callbacks.DROP])
def test_a_tap_on_a_closed_item_is_gone(open_view, conn, admin, user, action):
    view = open_view(create(conn, user))
    states.done(conn, user, view.item_id, "elsewhere", LATER)
    parts = (0,) if action == callbacks.DONE else ()

    out = view.send(callbacks.pack(callbacks.VIEW_ACT, view.item_id, action, *parts))

    assert (out.toast, out.calls, standing(admin, view.item_id)) == (GONE, (), 1)


def test_another_users_item_is_gone(open_view, conn, admin, user):
    other = uuid.uuid4()
    SEEDS["app_user"](admin, other)
    theirs = items.create(conn, other, NOW, "Ajeno").item_id
    view = open_view(create(conn, user))

    out = view.send(callbacks.pack(callbacks.VIEW_ACT, theirs, callbacks.DROP))

    assert (out.toast, out.calls, state(admin, theirs)) == (GONE, (), "open")


@pytest.mark.parametrize(
    "parts",
    [("zz",), (callbacks.DONE,), (callbacks.DONE, "x"), (callbacks.DROP, 1), (callbacks.UNDO_DONE, "x")],
)
def test_bad_data_is_gone(open_view, conn, admin, user, parts):
    view = open_view(create(conn, user))

    out = view.send(callbacks.pack(callbacks.VIEW_ACT, view.item_id, *parts))

    assert (out.toast, out.calls, state(admin, view.item_id)) == (GONE, (), "open")


def test_back_returns_to_the_same_page_and_filter_after_a_payment(open_view, conn, user):
    settings.registry.set_value(conn, user, PAGE_SIZE_KEY, 1, NOW)
    category_id = lists.add(conn, user, "category", "Casa")
    item_id = money(conn, user, "owe")
    items.edit(conn, user, item_id, NOW, category_id=category_id)
    place = [callbacks.PENDING_LIST, callbacks.BY_CATEGORY, callbacks.pack("", category_id)[1:], "2"]
    view = open_view(item_id, place)
    back = view.data(BACK)

    view.press(DONE)
    assert view.data(NOT_CLOSE) == callbacks.pack(callbacks.VIEW, item_id, *place)
    view.press("Pagado")

    assert view.data(BACK) == back == callbacks.pack(callbacks.LIST, *place)


def test_a_view_with_no_place_goes_back_to_the_first_page(open_view, conn, user):
    view = open_view(create(conn, user))
    data = view.data(DONE)
    view.keyboard = []

    view.send(data)

    assert view.data(BACK) == callbacks.pack(callbacks.LIST, *PLACE)


def test_the_reminder_message_is_marked_for_editing(open_view, conn, admin, user, queue):
    item_id = create(conn, user)
    row = queue.row(item_id)
    queue.send(row)

    open_view(item_id).press(DONE)

    query = "SELECT count(*) FROM outbox WHERE item_id = %s AND stale_at IS NOT NULL"
    assert admin.execute(query, [item_id]).fetchone()[0] == 1
