"""The buttons of an item's view: what they do, and the view drawn again (spec-telegram.md section 5)."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest

from brain import availability, bot, callbacks, follow_up, items, ledger, lists, settings, states, views
from brain.clock import FixedClock
from brain.screens import PAGE_SIZE_KEY
from seed import SEEDS
from test_messages import FRIDAY, LATER, NOW, admin, at, conn, create, no_holidays, queue, user  # noqa: F401  fixtures

GONE, ALREADY = "Eso ya no aplica", "Ya estaba hecho"
DONE, DROP, UNDO, BACK, NOT_CLOSE = "✓ Hecho", "Dejar", "Deshacer", "‹ Volver", "No cerrar"
CLOSE = "Cerrar"  # of held money
SNOOZE, SKIP, SWAP = "Posponer", "Saltar esta vez", "Cambiar turno"
EDIT, TITLE, NOTE, REMOVE = "Editar", "Título", "Nota", "Quitar"
LINK = "Relacionar"
DATE, REMIND, MONEY = "Fecha", "Avisos", "Dinero"
PLACE = ["p", "", "", "1"]


class View:
    """An item's view as the chat has it: the latest text and buttons."""

    def __init__(self, conn, user_id, item_id, place, now=LATER):
        self._conn, self._user_id, self.item_id = conn, user_id, item_id
        self._handlers = bot.ChatHandlers(FixedClock(now), {})
        self.text, self.keyboard = "", []
        self.send(callbacks.pack(callbacks.VIEW, item_id, *place))

    def send(self, data):
        message = {"message_id": 7, "chat": {"id": 5}, "reply_markup": {"inline_keyboard": self.keyboard}}
        out = self._handlers.tap(self._conn, self._user_id, {"data": data, "message": message})
        for call in out.calls:
            if call.method == "editMessageText":
                self.text = call.params["text"]
            if call.method in ("editMessageText", "editMessageReplyMarkup"):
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
    return lambda item_id, place=PLACE, now=LATER: View(conn, user, item_id, place, now)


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
    assert view.labels == [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [BACK]]

    out = view.press(DONE)

    assert (state(admin, view.item_id), out.toast, out.redraw) == ("done", None, True)
    assert view.labels == [[UNDO], [BACK]]
    assert "Hecho el" in view.text

    view.press(UNDO)

    assert (state(admin, view.item_id), view.labels) == (
        "open",
        [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [BACK]],
    )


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
    assert view.labels == [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [SKIP], [UNDO], [BACK]]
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
    assert (state(admin, view.item_id), view.labels) == (
        "open",
        [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [BACK]],
    )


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
    ("held", CLOSE, ["Devolví"]),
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
    assert view.labels == [[UNDO], ["Historial"], [BACK]]


@pytest.mark.parametrize(
    ("action", "choice"), [(DONE, "Pagado"), (DONE, "Me lo perdonaron"), (DROP, "Me lo perdonaron")]
)
def test_a_money_choice_after_the_balance_changed_is_asked_again(open_view, conn, admin, user, action, choice):
    view = open_view(money(conn, user, "owe"))
    view.press(action)
    ledger.record(conn, user, view.item_id, NOW, "repayment", Decimal(20), f"part:{view.item_id}")

    out = view.press(choice)

    assert out.toast == "El saldo cambió"
    assert view.text == "Foco\nQueda un saldo de 30 soles. ¿Qué pasó?"
    assert (state(admin, view.item_id), entries(admin, view.item_id)) == ("open", ["principal", "repayment"])

    view.press(choice)

    assert state(admin, view.item_id) == "done"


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


SNOOZES = ["1 hora", "Más tarde", "Mañana", "Otra fecha"]
ASK_ROW = ["Mantener", "Otra fecha", DROP]


def follow(admin, item_id, columns="paused_until, snooze_count, snooze_revision"):
    return admin.execute(f"SELECT {columns} FROM follow_up WHERE item_id = %s", [item_id]).fetchone()


def snooze(view, choice="1 hora"):
    view.press(SNOOZE)
    return view.press(choice)


def test_the_snooze_menu_changes_only_the_buttons(open_view, conn, admin, user):
    view = open_view(create(conn, user))
    before = view.text

    out = view.press(SNOOZE)

    assert (view.text, view.labels, out.redraw) == (before, [SNOOZES, [BACK]], False)
    assert follow(admin, view.item_id) == (None, 0, 0)
    view.press(BACK)
    assert view.labels == [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [BACK]]


@pytest.mark.parametrize("choice", SNOOZES[:3])
def test_each_snooze_and_its_undo(open_view, conn, admin, user, choice):
    view = open_view(create(conn, user))
    before = view.text

    out = snooze(view, choice)

    assert (follow(admin, view.item_id)[1:], out.redraw) == ((1, 1), True)
    assert follow(admin, view.item_id)[0] > LATER
    assert view.labels == [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [UNDO], [BACK]]

    view.press(UNDO)

    assert follow(admin, view.item_id)[:2] == (None, 0)
    assert (view.text, view.labels) == (before, [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [BACK]])


def test_later_is_hidden_once_no_free_time_starts_today(open_view, conn, user):
    view = open_view(create(conn, user), now=at(23))

    view.press(SNOOZE)

    assert view.labels == [["1 hora", "Mañana", "Otra fecha"], [BACK]]


def test_an_old_menu_is_gone(open_view, conn, admin, user):
    view = open_view(create(conn, user))
    view.press(SNOOZE)
    data = view.data("1 hora")
    view.send(data)
    stored = follow(admin, view.item_id)

    out = view.send(data)

    assert (out.toast, out.calls, follow(admin, view.item_id)) == (GONE, (), stored)


def test_the_third_snooze_asks_keep_or_drop_and_keep_answers(open_view, conn, admin, user):
    view = open_view(create(conn, user))
    for _ in range(3):
        snooze(view)

    assert view.text == "Foco\nSigue pendiente, ¿qué hago?"
    assert view.labels == [ASK_ROW, [UNDO], [BACK]]

    out = view.press("Mantener")

    assert follow(admin, view.item_id)[:2] == (None, 0)
    assert (out.toast, view.labels) == ("Se mantiene", [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [BACK]])


def test_another_date_of_keep_or_drop_asks_for_the_new_date(open_view, conn, user):
    view = open_view(create(conn, user))
    for _ in range(3):
        snooze(view)

    out = view.press("Otra fecha")

    [question] = out.asks
    assert (question.kind, question.subject, question.seen) == ("reschedule", "view", 3)


def test_another_date_after_the_item_moved_on_is_gone(open_view, conn, user):
    item_id = create(conn, user)
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "week")
    view = open_view(item_id)
    for _ in range(3):
        snooze(view)
    data = view.data("Otra fecha")
    states.done(conn, user, item_id, "elsewhere", LATER)

    out = view.send(data)

    assert (out.toast, out.asks) == (GONE, ())


def test_another_date_of_the_menu_asks_the_snooze(open_view, conn, user):
    view = open_view(create(conn, user))
    view.press(SNOOZE)

    out = view.press("Otra fecha")

    [question] = out.asks
    assert (question.kind, question.subject, question.seen) == ("snooze", "view", 0)


def test_skip_moves_a_repeating_item_once(open_view, conn, admin, user):
    item_id = create(conn, user)
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "week")
    before = day_of(admin, item_id)
    view = open_view(item_id)
    assert view.labels == [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [SKIP], [BACK]]
    data = view.data(SKIP)

    view.send(data)
    out = view.send(data)

    assert (out.toast, day_of(admin, item_id)) == (GONE, before + timedelta(days=7))


@pytest.mark.parametrize("bill", [True, False], ids=["a bill", "a one off"])
def test_skip_is_not_offered(open_view, conn, user, bill):
    item_id = create(conn, user)
    if bill:
        ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
        follow_up.set_repeat(conn, user, item_id, NOW, 1, "month")

    assert open_view(item_id).labels == [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [BACK]]


def test_swap_turns_once(open_view, conn, admin, user):
    item_id = create(conn, user)
    person_id = lists.add(conn, user, "person", "Ana")
    items.add_person(conn, user, item_id, NOW, person_id, "with")
    follow_up.set_turn(conn, user, item_id, NOW, 7)
    view = open_view(item_id)
    assert view.labels == [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [SWAP], [BACK]]
    data = view.data(SWAP)

    swapped = view.send(data)
    anchor = follow(admin, item_id, "turn_anchor")
    again = view.send(data)

    assert (swapped.toast, again.toast) == ("Turno cambiado", GONE)
    assert anchor == (NOW.date() + timedelta(days=7),) == follow(admin, item_id, "turn_anchor")


EDIT_MENU = [
    [TITLE, NOTE, "Categoría"], ["Proyecto", "Personas", "Relacionar"], ["Urgente: no", "Privado: no"],
    ["Cuándo: tiempo libre", "En viaje: ?"], [BACK],
]  # fmt: skip


def note_of(admin, item_id):
    return admin.execute("SELECT note FROM item WHERE id = %s", [item_id]).fetchone()[0]


def test_the_edit_menu_asks_the_title_and_the_note(open_view, conn, user):
    view = open_view(create(conn, user))

    view.press(EDIT)
    assert view.labels == EDIT_MENU

    for label, kind in ((TITLE, "title"), (NOTE, "note")):
        out = view.press(label)
        [question] = out.asks
        assert (question.kind, question.subject, out.calls) == (kind, "view", ())
    assert view.labels == EDIT_MENU


def test_a_note_is_removed_once(open_view, conn, admin, user):
    item_id = create(conn, user)
    items.edit(conn, user, item_id, NOW, note="Llevar el recibo")
    view = open_view(item_id)
    view.press(EDIT)

    view.press(NOTE)
    assert view.labels == [[REMOVE], [BACK]]
    data = view.data(REMOVE)

    view.send(data)
    assert (note_of(admin, item_id), view.labels) == (None, [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [BACK]])
    assert view.send(data).toast == GONE


def column(admin, item_id, name):
    return admin.execute(f"SELECT {name} FROM item WHERE id = %s", [item_id]).fetchone()[0]


def availability_of(admin, item_id, name):
    query = f"SELECT {name} FROM item_availability WHERE item_id = %s"
    return admin.execute(query, [item_id]).fetchone()[0]


@pytest.mark.parametrize(("label", "name"), [("Urgente", "urgent"), ("Privado", "is_private")])
def test_a_switch_goes_both_ways_and_a_double_tap_has_one_effect(open_view, conn, admin, user, label, name):
    view = open_view(create(conn, user))
    view.press(EDIT)
    data = view.data(f"{label}: no")

    view.send(data)
    view.send(data)

    assert column(admin, view.item_id, name) is True
    view.press(EDIT)
    view.press(f"{label}: sí")
    assert column(admin, view.item_id, name) is False


def test_making_private_marks_the_reminder_for_editing(open_view, conn, admin, user, queue):
    item_id = create(conn, user)
    queue.send(queue.row(item_id))
    view = open_view(item_id)
    view.press(EDIT)

    view.press("Privado: no")

    query = "SELECT count(*) FROM outbox WHERE item_id = %s AND stale_at IS NOT NULL"
    assert admin.execute(query, [item_id]).fetchone()[0] == 1


@pytest.mark.parametrize(
    ("label", "moment"), [("tiempo libre", "free"), ("trabajo", "work"), ("oficina", "office"), ("cualquiera", "any")]
)
def test_each_moment_is_set(open_view, conn, admin, user, label, moment):
    view = open_view(create(conn, user))
    view.press(EDIT)
    view.press("Cuándo: tiempo libre")

    view.press(label)

    assert availability_of(admin, view.item_id, "moment") == moment
    view.press(EDIT)
    assert f"Cuándo: {label}" in view.labels[3]


def test_a_moment_changes_the_next_reminder(open_view, conn, admin, user):
    view = open_view(create(conn, user))
    query = "SELECT next_fire_at FROM follow_up WHERE item_id = %s"
    before = admin.execute(query, [view.item_id]).fetchone()[0]
    view.press(EDIT)
    view.press("Cuándo: tiempo libre")

    view.press("trabajo")

    assert admin.execute(query, [view.item_id]).fetchone()[0] != before


def test_on_a_trip_goes_from_unknown_to_each_value(open_view, conn, admin, user):
    view = open_view(create(conn, user))
    for before, choice, value in (("?", "se pausa", True), ("se pausa", "sigue", False)):
        view.press(EDIT)
        view.press(f"En viaje: {before}")

        view.press(choice)

        assert availability_of(admin, view.item_id, "needs_home") is value


def test_the_same_trip_value_keeps_a_confirmed_pause(open_view, conn, admin, user):
    item_id = items.create(conn, user, NOW, "Foco", dates={"due": items.Day(FRIDAY, FRIDAY)}).item_id
    trip_id = availability.add_trip(conn, user, NOW, FRIDAY, FRIDAY).id
    availability.set_needs_home(conn, user, NOW, item_id, True, trip_id, confirm=True)
    view = open_view(item_id)
    view.press(EDIT)
    view.press("En viaje: se pausa")

    view.press("se pausa")

    assert availability_of(admin, item_id, "confirmed_trip_id") == trip_id


def test_a_switch_on_a_closed_item_is_gone(open_view, conn, admin, user):
    view = open_view(create(conn, user))
    view.press(EDIT)
    data = view.data("Urgente: no")
    states.done(conn, user, view.item_id, "elsewhere", LATER)

    out = view.send(data)

    assert (out.toast, out.calls, column(admin, view.item_id, "urgent")) == (GONE, (), False)


CATEGORY, PROJECT, PEOPLE, NEW = "Categoría", "Proyecto", "Personas", "Nuevo…"
WITH, FOR, OTHER_SIDE = "con", "para", "la otra parte"
KINDS = [("category", CATEGORY), ("project", PROJECT)]


def add(conn, user_id, kind, *names):
    return [lists.add(conn, user_id, kind, name) for name in names]


def picker(view, button, role=None):
    """Open the list of a category, a project or a person in a role, from the view."""
    view.press(EDIT)
    view.press(button)
    if role:
        view.press(role)


def assigned(admin, item_id, kind):
    query = f"SELECT c.name FROM item AS i JOIN {kind} AS c ON c.id = i.{kind}_id WHERE i.id = %s"
    row = admin.execute(query, [item_id]).fetchone()
    return row[0] if row else None


def people(admin, item_id):
    query = (
        "SELECT p.name, ip.role FROM item_person AS ip JOIN person AS p ON p.id = ip.person_id"
        " WHERE ip.item_id = %s ORDER BY ip.role, p.name"
    )
    return admin.execute(query, [item_id]).fetchall()


@pytest.mark.parametrize(("kind", "button"), KINDS)
def test_a_category_or_project_is_set_changed_and_removed(open_view, conn, admin, user, kind, button):
    add(conn, user, kind, "Casa", "Auto")
    view = open_view(create(conn, user))
    view.press(EDIT)
    assert view.labels == EDIT_MENU
    view.press(button)
    assert view.labels == [["Auto"], ["Casa"], [NEW], [BACK]]

    out = view.press("Casa")

    assert (assigned(admin, view.item_id, kind), out.redraw) == ("Casa", True)
    assert view.labels == [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [BACK]]

    picker(view, button)
    assert view.labels == [["Auto"], ["✓ Casa"], [REMOVE, NEW], [BACK]]
    view.press("Auto")
    assert assigned(admin, view.item_id, kind) == "Auto"

    picker(view, button)
    view.press(REMOVE)
    assert assigned(admin, view.item_id, kind) is None


@pytest.mark.parametrize(("kind", "button"), KINDS)
def test_a_double_tap_on_add_and_on_remove_has_one_effect(open_view, conn, admin, user, kind, button):
    add(conn, user, kind, "Casa")
    view = open_view(create(conn, user))
    picker(view, button)
    choose = view.data("Casa")
    view.send(choose)
    view.send(choose)
    assert assigned(admin, view.item_id, kind) == "Casa"

    picker(view, button)
    remove = view.data(REMOVE)
    view.send(remove)
    out = view.send(remove)

    assert (out.toast, assigned(admin, view.item_id, kind)) == (GONE, None)


def test_a_stale_remove_leaves_the_category_that_replaced_it(open_view, conn, admin, user):
    casa, auto = add(conn, user, "category", "Casa", "Auto")
    view = open_view(create(conn, user))
    items.edit(conn, user, view.item_id, NOW, category_id=casa)
    picker(view, CATEGORY)
    remove = view.data(REMOVE)
    items.edit(conn, user, view.item_id, NOW, category_id=auto)

    out = view.send(remove)

    assert (out.toast, assigned(admin, view.item_id, "category")) == (GONE, "Auto")


@pytest.mark.parametrize(("role", "code"), [(OTHER_SIDE, "counterparty"), (WITH, "with"), (FOR, "for"), ("de", "from")])
def test_a_person_is_added_and_removed_in_each_role(open_view, conn, admin, user, role, code):
    add(conn, user, "person", "Ana")
    view = open_view(create(conn, user))
    view.press(EDIT)
    view.press(PEOPLE)
    assert view.labels == [[OTHER_SIDE, WITH], [FOR, "de"], [BACK]]
    view.press(role)

    view.press("Ana")

    assert people(admin, view.item_id) == [("Ana", code)]

    picker(view, PEOPLE, role)
    assert view.labels == [["✓ Ana · Quitar"], [NEW], [BACK]]
    remove = view.data("✓ Ana · Quitar")
    view.send(remove)
    assert people(admin, view.item_id) == []
    assert view.send(remove).toast == GONE


def test_one_person_takes_two_roles_and_a_double_tap_adds_once(open_view, conn, admin, user):
    add(conn, user, "person", "Ana")
    view = open_view(create(conn, user))
    for role in (WITH, FOR):
        picker(view, PEOPLE, role)
        choose = view.data("Ana")
        view.send(choose)
        view.send(choose)

    assert people(admin, view.item_id) == [("Ana", "for"), ("Ana", "with")]


def test_the_counterparty_of_a_money_item_is_replaced_and_never_removed(open_view, conn, admin, user):
    ana, _ = add(conn, user, "person", "Ana", "Beto")
    view = open_view(money(conn, user, "owe"))
    items.add_person(conn, user, view.item_id, NOW, ana, "counterparty")
    picker(view, PEOPLE, "a quien pagar")
    assert view.labels == [["✓ Ana"], ["Beto"], [NEW], [BACK]]

    view.press("Beto")

    assert people(admin, view.item_id) == [("Beto", "counterparty")]


def test_a_stale_remove_of_a_money_counterparty_is_gone(open_view, conn, admin, user):
    ana = add(conn, user, "person", "Ana")[0]
    view = open_view(create(conn, user))
    items.add_person(conn, user, view.item_id, NOW, ana, "counterparty")
    picker(view, PEOPLE, OTHER_SIDE)
    remove = view.data("✓ Ana · Quitar")
    ledger.set_money(conn, user, view.item_id, NOW, "owe", "PEN")

    out = view.send(remove)

    assert (out.toast, people(admin, view.item_id)) == (GONE, [("Ana", "counterparty")])


def test_removing_the_last_with_person_ends_the_turns(open_view, conn, admin, user):
    ana, beto = add(conn, user, "person", "Ana", "Beto")
    view = open_view(create(conn, user))
    for person in (ana, beto):
        items.add_person(conn, user, view.item_id, NOW, person, "with")
    follow_up.set_turn(conn, user, view.item_id, NOW, 7)

    for name, turns in (("Ana", 7), ("Beto", None)):
        picker(view, PEOPLE, WITH)
        view.press(f"✓ {name} · Quitar")

        assert follow(admin, view.item_id, "turn_days")[0] == turns


def test_archived_entries_are_left_out_of_the_list(open_view, conn, user):
    old, _ = add(conn, user, "person", "Ana", "Beto")
    lists.archive(conn, user, "person", old, NOW)
    view = open_view(create(conn, user))

    picker(view, PEOPLE, WITH)

    assert view.labels == [["Beto"], [NEW], [BACK]]


def test_an_archived_person_of_the_item_can_still_be_removed(open_view, conn, admin, user):
    ana = add(conn, user, "person", "Ana")[0]
    view = open_view(create(conn, user))
    items.add_person(conn, user, view.item_id, NOW, ana, "with")
    lists.archive(conn, user, "person", ana, NOW)
    picker(view, PEOPLE, WITH)

    view.press("✓ Ana · Quitar")

    assert people(admin, view.item_id) == []


@pytest.mark.parametrize("gone_by", ["removed", "archived"])
def test_an_entry_gone_since_the_list_was_shown_is_gone(open_view, conn, admin, user, gone_by):
    casa = add(conn, user, "project", "Casa")[0]
    view = open_view(create(conn, user))
    picker(view, PROJECT)
    choose = view.data("Casa")
    if gone_by == "removed":
        admin.execute("DELETE FROM project WHERE id = %s", [casa])
    else:
        lists.archive(conn, user, "project", casa, NOW)

    out = view.send(choose)

    assert (out.toast, assigned(admin, view.item_id, "project")) == (GONE, None)


def test_more_entries_than_a_page_are_paged(open_view, conn, admin, user):
    settings.registry.set_value(conn, user, PAGE_SIZE_KEY, 2, NOW)
    add(conn, user, "category", "A", "B", "C")
    view = open_view(create(conn, user), place=["p", "", "", "2"])
    picker(view, CATEGORY)
    assert view.labels == [["A"], ["B"], ["Siguiente ›"], [NEW], [BACK]]

    view.press("Siguiente ›")

    assert view.labels == [["C"], ["‹ Anterior"], [NEW], [BACK]]
    view.press("C")
    assert assigned(admin, view.item_id, "category") == "C"
    assert view.data(BACK) == callbacks.pack(callbacks.LIST, "p", "", "", "2")


@pytest.mark.parametrize("values", [("x", 1), ("c", 0), ("c",)])
def test_a_bad_picker_tap_is_gone(open_view, conn, user, values):
    view = open_view(create(conn, user))

    out = view.send(callbacks.pack(callbacks.VIEW_ACT, view.item_id, callbacks.PICK_MENU, *values))

    assert (out.toast, out.calls) == (GONE, ())


def test_a_menu_does_not_open_on_a_closed_item(open_view, conn, admin, user):
    view = open_view(create(conn, user))
    states.done(conn, user, view.item_id, "elsewhere", LATER)

    out = view.send(callbacks.pack(callbacks.VIEW_ACT, view.item_id, callbacks.EDIT_MENU))

    assert (out.toast, out.calls) == (GONE, ())


def test_a_menu_tap_looks_for_mentions_once(open_view, conn, user, monkeypatch):
    """Only the view that is redrawn looks: a second look is a second read of every open item."""
    create(conn, user, "Maleta")
    for kind, name in (("person", "Ana"), ("category", "Casa"), ("project", "Auto")):
        add(conn, user, kind, name)
    view = open_view(create(conn, user))
    scans = []
    mentions = views._mentions
    monkeypatch.setattr(views, "_mentions", lambda *args: scans.append(args) or mentions(*args))

    def once(tap, label):
        scans.clear()
        tap(label)
        assert len(scans) == 1, label

    view.press(EDIT)
    once(view.press, LINK)
    once(view.press, "Maleta")
    view.press(EDIT)
    once(view.press, LINK)
    once(view.press, "✓ Maleta · Quitar")
    for button, role, name in ((CATEGORY, None, "Casa"), (PROJECT, None, "Auto"), (PEOPLE, WITH, "Ana")):
        view.press(EDIT)
        once(view.press, button)
        if role:
            once(view.press, role)
        once(view.press, name)
