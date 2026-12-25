"""«Dinero» on an item's view: the money record (spec-ledger.md, spec-telegram.md section 5)."""

import uuid
from decimal import Decimal

import pytest

from brain import callbacks, follow_up, items, ledger, lists
from seed import SEEDS
from test_messages import NOW, admin, conn, create, queue, user  # noqa: F401  fixtures
from test_view_taps import BACK, GONE, PLACE, View, entries, money, open_view  # noqa: F401  fixtures

MONEY, CURRENCY, DIRECTION, REMOVE = "Dinero", "Moneda", "Dirección", "Quitar dinero"
OWE, OWED, HELD, ADVANCE = "Lo debo", "Me deben", "Lo guardo", "Adelanté"
SOLES, DOLLARS = "Soles", "Dólares"
REFUSED = "Ese cambio no se puede hacer"
TOTAL, USUAL, CHANGE, DROP = "Total acordado", "Monto habitual", "Cambiar", "Quitar"
NEW = [[OWE, OWED, HELD, ADVANCE], [BACK]]
# The entry buttons of each direction, those of a balance first.
ENTRIES = {
    "owe": [["Debo", "Pagué"], ["Subió", "Bajó", "Me perdonaron"]],
    "owed": [["Me deben", "Me pagaron"], ["Subió", "Bajó", "Perdoné"]],
    "held": [["Guardé", "Devolví"]],
    "advance": [["Adelanté", "Me devolvieron"]],
}
# With no amount yet, only the principal is offered.
FIRST = {direction: [rows[0][:1]] for direction, rows in ENTRIES.items()}
NOTHING_LIVE = [[CURRENCY, DIRECTION], [REMOVE], [BACK]]
# An advance also has its total, a repeating item its usual amount, first among the changes.
ADVANCE_NOTHING_LIVE = [[TOTAL, CURRENCY, DIRECTION], [REMOVE], [BACK]]
BILL = [[USUAL, CURRENCY, DIRECTION], [REMOVE], [BACK]]


def record(admin, item_id):
    query = "SELECT direction, currency, agreed_total FROM money WHERE item_id = %s"
    return admin.execute(query, [item_id]).fetchone()


def amounts(admin, item_id):
    query = "SELECT entry_type, amount, currency FROM ledger_entry WHERE item_id = %s ORDER BY recorded_at, entry_type"
    return admin.execute(query, [item_id]).fetchall()


def with_person(conn, user_id, item_id, name="Ana"):
    person_id = lists.add(conn, user_id, "person", name)
    items.add_person(conn, user_id, item_id, NOW, person_id, "counterparty")
    return person_id


def recorded(conn, user_id, direction, total=None, amount=None):
    item_id = create(conn, user_id)
    ledger.set_money(conn, user_id, item_id, NOW, direction, "PEN", total)
    if amount:
        ledger.record(conn, user_id, item_id, NOW, "principal", Decimal(amount), f"principal:{item_id}")
    return item_id


@pytest.mark.parametrize(
    "label, direction", [(OWE, "owe"), (OWED, "owed"), (HELD, "held"), (ADVANCE, "advance")]
)
def test_each_direction_makes_a_record_in_the_default_currency(open_view, conn, admin, user, label, direction):
    view = open_view(create(conn, user))
    view.press(MONEY)
    assert view.labels == NEW

    out = view.press(label)

    assert (record(admin, view.item_id), out.toast, out.redraw) == ((direction, "PEN", None), None, True)
    view.press(MONEY)
    assert view.labels == [*FIRST[direction], *(ADVANCE_NOTHING_LIVE if direction == "advance" else NOTHING_LIVE)]


@pytest.mark.parametrize("direction", ENTRIES)
def test_each_direction_has_its_entries(open_view, conn, admin, user, direction):
    view = open_view(money(conn, user, direction))

    view.press(MONEY)

    changes = [TOTAL, CURRENCY] if direction == "advance" else [CURRENCY]
    assert view.labels == [*ENTRIES[direction], changes, [BACK]]


def test_a_repeating_item_has_no_entry_buttons(open_view, conn, admin, user):
    item_id = recorded(conn, user, "owe")
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "month")
    view = open_view(item_id)

    view.press(MONEY)

    assert view.labels == BILL


def test_a_reversed_principal_with_a_live_raise_offers_only_the_principal(open_view, conn, admin, user):
    item_id = money(conn, user, "owe")
    ledger.record(conn, user, item_id, NOW, "adjustment_up", Decimal(10), "up:1")
    [first] = [each for each in ledger.history(conn, user, item_id) if each.entry_type == "principal"]
    ledger.reverse(conn, user, first.id, NOW, "reversed:1")
    view = open_view(item_id)

    view.press(MONEY)

    assert view.labels == [*FIRST["owe"], [BACK]]


@pytest.mark.parametrize("entry_type", ["write_off", "adjustment_up", "occurrence_payment"])
def test_a_button_for_an_entry_the_record_does_not_take_is_gone(open_view, conn, admin, user, entry_type):
    view = open_view(money(conn, user, "held"))

    out = view.send(callbacks.pack(callbacks.VIEW_ACT, view.item_id, callbacks.ASK_ENTRY, entry_type))

    assert (out.toast, out.asks) == (GONE, ())


def test_a_repeating_item_is_only_owed_one_way_or_the_other(open_view, conn, admin, user):
    item_id = create(conn, user)
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "month")
    view = open_view(item_id)
    view.press(MONEY)
    assert view.labels == [[OWE, OWED], [BACK]]

    view.press(OWE)
    view.press(MONEY)
    view.press(DIRECTION)

    assert view.labels == [[OWE, OWED], [BACK]]


def test_an_item_that_repeats_from_done_has_no_money(open_view, conn, admin, user):
    item_id = create(conn, user)
    old = open_view(item_id)
    old.press(MONEY)
    data = old.data(OWE)
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "month", "done")

    out = old.send(data)

    assert (out.toast, record(admin, item_id)) == (REFUSED, None)
    assert MONEY not in [label for row in open_view(item_id).labels for label in row]


def test_the_currency_changes_with_no_entry(open_view, conn, admin, user):
    view = open_view(recorded(conn, user, "owe"))
    view.press(MONEY)
    view.press(CURRENCY)
    assert view.labels == [[SOLES, DOLLARS], [BACK]]

    view.press(DOLLARS)

    assert record(admin, view.item_id) == ("owe", "USD", None)


def test_a_single_principal_is_rewritten_in_the_new_currency(open_view, conn, admin, user):
    view = open_view(money(conn, user, "owe"))
    view.press(MONEY)
    assert view.labels == [*ENTRIES["owe"], [CURRENCY], [BACK]]
    view.press(CURRENCY)

    view.press(DOLLARS)

    assert record(admin, view.item_id) == ("owe", "USD", None)
    assert entries(admin, view.item_id) == ["principal", "principal", "reversal"]
    assert "50 dólares" in view.text


def test_more_than_a_principal_leaves_nothing_to_change(open_view, conn, admin, user):
    item_id = money(conn, user, "owe")
    ledger.record(conn, user, item_id, NOW, "repayment", Decimal(10), "paid:1")
    view = open_view(item_id)

    view.press(MONEY)

    assert view.labels == [*ENTRIES["owe"], [BACK]]


def test_a_reversed_principal_allows_the_changes_but_not_removal(open_view, conn, admin, user):
    item_id = money(conn, user, "owe")
    [entry] = ledger.history(conn, user, item_id)
    ledger.reverse(conn, user, entry.id, NOW, "reversed:1")
    view = open_view(item_id)

    view.press(MONEY)

    assert view.labels == [*FIRST["owe"], [CURRENCY, DIRECTION], [BACK]]


def test_an_advance_keeps_its_total_on_a_new_currency_and_on_its_own_direction(open_view, conn, admin, user):
    view = open_view(recorded(conn, user, "advance", Decimal(900)))
    view.press(MONEY)
    view.press(CURRENCY)
    view.press(DOLLARS)
    assert record(admin, view.item_id) == ("advance", "USD", Decimal(900))

    view.press(MONEY)
    view.press(DIRECTION)
    view.press(ADVANCE)

    assert record(admin, view.item_id) == ("advance", "USD", Decimal(900))


def test_leaving_advance_drops_the_total(open_view, conn, admin, user):
    view = open_view(recorded(conn, user, "advance", Decimal(900)))
    view.press(MONEY)
    view.press(DIRECTION)
    assert view.labels == [[OWE, OWED, HELD, ADVANCE], [BACK]]

    view.press(OWED)

    assert record(admin, view.item_id) == ("owed", "PEN", None)


def test_remove_takes_the_record_off(open_view, conn, admin, user):
    view = open_view(recorded(conn, user, "owe"))
    view.press(MONEY)

    out = view.press(REMOVE)

    assert (record(admin, view.item_id), out.toast, out.redraw) == (None, None, True)


def test_a_remove_after_an_entry_is_refused(open_view, conn, admin, user):
    item_id = recorded(conn, user, "owe")
    view = open_view(item_id)
    view.press(MONEY)
    data = view.data(REMOVE)
    ledger.record(conn, user, item_id, NOW, "principal", Decimal(5), "principal:late")

    out = view.send(data)

    assert (out.toast, record(admin, item_id)) == (REFUSED, ("owe", "PEN", None))


@pytest.mark.parametrize("change", ["currency", "direction"])
def test_the_held_money_of_a_person_is_taken(open_view, conn, admin, user, change):
    other = recorded(conn, user, "held")
    person_id = with_person(conn, user, other)
    item_id = create(conn, user, "Caja")
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN" if change == "direction" else "USD")
    items.add_person(conn, user, item_id, NOW, person_id, "counterparty")
    if change == "currency":
        ledger.set_money(conn, user, item_id, NOW, "held", "USD")
        ledger.record(conn, user, item_id, NOW, "principal", Decimal(30), "principal:caja")
    before = record(admin, item_id), amounts(admin, item_id)
    view = open_view(item_id)
    view.press(MONEY)
    view.press(DIRECTION if change == "direction" else CURRENCY)

    out = view.press(HELD if change == "direction" else SOLES)

    # The rewrite of the principal is undone with the refused change.
    assert (record(admin, item_id), amounts(admin, item_id)) == before
    [said] = [call for call in out.calls if call.method == "sendMessage"]
    assert said.params["text"] == "Ya guardas dinero de Ana en «Foco»"
    [[button]] = said.params["reply_markup"]["inline_keyboard"]
    assert callbacks.unpack(button["callback_data"]) == (callbacks.VIEW, [callbacks._text(other), *PLACE])


def test_two_counterparties_are_refused(open_view, conn, admin, user):
    item_id = create(conn, user)
    with_person(conn, user, item_id, "Ana")
    with_person(conn, user, item_id, "Beto")
    view = open_view(item_id)
    view.press(MONEY)

    out = view.press(OWE)

    assert (out.toast, record(admin, item_id)) == (REFUSED, None)


def test_an_old_menu_of_a_new_record_never_rewrites_one(open_view, conn, admin, user):
    view = open_view(create(conn, user))
    view.press(MONEY)
    data = view.data(OWED)
    ledger.set_money(conn, user, view.item_id, NOW, "advance", "USD", Decimal(900))

    out = view.send(data)

    assert (out.toast, out.calls, record(admin, view.item_id)) == (GONE, (), ("advance", "USD", Decimal(900)))


@pytest.mark.parametrize("label", [CURRENCY, DIRECTION, REMOVE])
def test_an_old_menu_of_a_removed_record_is_gone(open_view, conn, admin, user, label):
    view = open_view(recorded(conn, user, "owe"))
    view.press(MONEY)
    data = view.data(label)
    ledger.remove_money(conn, user, view.item_id, NOW)

    out = view.send(data)

    assert (out.toast, record(admin, view.item_id)) == (GONE, None)


def test_a_closed_item_takes_no_money(open_view, conn, admin, user):
    view = open_view(create(conn, user))
    menu = view.data(MONEY)
    view.press(MONEY)
    data = view.data(OWE)
    ledger.done(conn, user, view.item_id, "done:1", NOW)

    assert (view.send(menu).toast, view.send(data).toast, record(admin, view.item_id)) == (GONE, GONE, None)
    assert MONEY not in [label for row in open_view(view.item_id).labels for label in row]


def test_another_users_item_is_gone(open_view, conn, admin, user):
    other = uuid.uuid4()
    SEEDS["app_user"](admin, other)
    theirs = items.create(conn, other, NOW, "Ajeno").item_id
    view = open_view(create(conn, user))

    for action, values in ((callbacks.MONEY_MENU, ()), (callbacks.NEW_MONEY, ("owe",)), (callbacks.REMOVE_MONEY, ())):
        out = view.send(callbacks.pack(callbacks.VIEW_ACT, theirs, action, *values))

        assert (out.toast, out.calls) == (GONE, ())


def test_back_returns_to_the_same_list_and_page(open_view, conn, admin, user):
    place = [callbacks.PENDING_LIST, "", "", "2"]
    view = open_view(create(conn, user), place)
    view.press(MONEY)
    view.press(OWE)
    view.press(MONEY)
    view.press(CURRENCY)

    view.press(BACK)

    assert view.data(BACK) == callbacks.pack(callbacks.LIST, *place)


def usual_of(admin, item_id):
    return admin.execute("SELECT usual_amount FROM money WHERE item_id = %s", [item_id]).fetchone()[0]


def bill(conn, user_id):
    item_id = recorded(conn, user_id, "owe")
    follow_up.set_repeat(conn, user_id, item_id, NOW, 1, "month")
    return item_id


@pytest.mark.parametrize("field", ["total", "usual"])
def test_an_unset_field_asks_at_once(open_view, conn, admin, user, field):
    item_id = recorded(conn, user, "advance") if field == "total" else bill(conn, user)
    view = open_view(item_id)
    view.press(MONEY)

    out = view.press(TOTAL if field == "total" else USUAL)

    label = TOTAL if field == "total" else USUAL
    [asked] = out.asks
    assert (asked.text, asked.subject) == (f"¿Cuánto? {label} · «Foco»", callbacks.FIELDS[field == "usual"])


@pytest.mark.parametrize("field", ["total", "usual"])
def test_a_set_field_is_changed_or_removed(open_view, conn, admin, user, field):
    if field == "total":
        item_id = recorded(conn, user, "advance", Decimal(900))
        label = TOTAL
    else:
        item_id = bill(conn, user)
        ledger.set_usual_amount(conn, user, item_id, NOW, Decimal(50))
        label = USUAL
    view = open_view(item_id)
    view.press(MONEY)
    view.press(label)
    assert view.labels == [[CHANGE, DROP], [BACK]]
    [asked] = view.press(CHANGE).asks
    assert asked.text == f"¿Cuánto? {label} · «Foco»"

    out = view.press(DROP)

    assert (out.toast, out.redraw) == (None, True)
    assert (record(admin, item_id)[2], usual_of(admin, item_id)) == (None, None)


@pytest.mark.parametrize("action", [callbacks.ASK_FIELD, callbacks.REMOVE_FIELD, callbacks.FIELD_MENU])
def test_a_field_the_item_no_longer_takes_is_gone(open_view, conn, admin, user, action):
    owed = recorded(conn, user, "owe")
    for field in callbacks.FIELDS:
        view = open_view(owed)

        out = view.send(callbacks.pack(callbacks.VIEW_ACT, owed, action, field))

        assert (out.toast, out.asks, record(admin, owed)) == (GONE, (), ("owe", "PEN", None))


def test_done_on_a_bill_with_a_usual_amount_offers_it_under_the_view(open_view, conn, admin, user):
    item_id = bill(conn, user)
    ledger.set_usual_amount(conn, user, item_id, NOW, Decimal(80))
    view = open_view(item_id)

    out = view.press("✓ Hecho")

    [said] = [call for call in out.calls if call.method == "sendMessage"]
    [row] = said.params["reply_markup"]["inline_keyboard"]
    assert [button["text"] for button in row] == ["80 soles", "Otro monto"]
    assert (said.params["text"], out.asks, amounts(admin, item_id)) == ("¿Cuánto fue? Foco", (), [])
