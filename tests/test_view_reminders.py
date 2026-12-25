"""«Avisos» of an item's view: how often it reminds, its repeat and what ignoring leads to."""

from datetime import date
from decimal import Decimal

import pytest

from brain import callbacks, follow_up, items, ledger, lists, settings, states, view_taps
from brain.db.session import as_user
from test_messages import LATER, NOW, admin, conn, create, no_holidays, queue, user  # noqa: F401  fixtures
from test_view_taps import BACK, DATE, DONE, DROP, EDIT, GONE, MONEY, REMIND, SNOOZE, open_view  # noqa: F401  fixture

PACE, REPEAT, IGNORE = "Cada cuánto", "Repetir", "Si lo ignoro"
TURNS, WAIT, LINK = "Turnos", "Esperar a", "Relacionar"
NO_TURNS, NO_WAIT, NEXT, PREVIOUS = "Sin turnos", "No esperar", "Siguiente ›", "‹ Anterior"
FROM_DATE, FROM_DONE, NO_REPEAT = "Desde la fecha", "Desde que lo hago", "No se repite"


def follow(admin, item_id, columns):
    return admin.execute(f"SELECT {columns} FROM follow_up WHERE item_id = %s", [item_id]).fetchone()


def pace(admin, item_id):
    return follow(admin, item_id, "pace_every, pace_unit")


def repeat(admin, item_id):
    return follow(admin, item_id, "repeat_every, repeat_unit, repeat_from")


def menu(view, *path):
    view.press(REMIND)
    for label in path:
        view.press(label)


def test_the_menus_change_only_the_buttons(open_view, conn, user):
    view = open_view(create(conn, user))
    assert view.labels == [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [BACK]]
    before = view.text

    view.press(REMIND)
    assert (view.text, view.labels) == (before, [[PACE, REPEAT, IGNORE], [TURNS, WAIT], [BACK]])
    view.press(PACE)
    assert view.labels == [
        ["cada hora", "cada 2 horas", "cada 4 horas"], ["cada día", "cada 3 días", "cada 7 días"],
        ["Normal"], [BACK],
    ]  # fmt: skip
    view.press(BACK)
    menu(view, REPEAT)
    assert view.labels == [[FROM_DATE, FROM_DONE], [NO_REPEAT], [BACK]]
    view.press(FROM_DATE)
    assert view.labels == [["cada día", "cada semana", "cada 15 días"], ["cada mes", "cada año"], [BACK]]


@pytest.mark.parametrize(
    ("label", "stored"),
    [("cada hora", (1, "hour")), ("cada 2 horas", (2, "hour")), ("cada 4 horas", (4, "hour")),
     ("cada día", (1, "day")), ("cada 3 días", (3, "day")), ("cada 7 días", (7, "day"))],
)  # fmt: skip
def test_each_pace_and_back_to_normal(open_view, conn, admin, user, label, stored):
    view = open_view(create(conn, user))
    menu(view, PACE)

    out = view.press(label)

    assert (pace(admin, view.item_id), out.redraw) == (stored, True)
    assert view.labels == [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [BACK]]
    menu(view, PACE)
    view.press("Normal")
    assert pace(admin, view.item_id) == (None, None)


@pytest.mark.parametrize(("source", "repeat_from"), [(FROM_DATE, "date"), (FROM_DONE, "done")])
@pytest.mark.parametrize(
    ("label", "stored"),
    [("cada día", (1, "day")), ("cada semana", (1, "week")), ("cada 15 días", (15, "day")),
     ("cada mes", (1, "month")), ("cada año", (1, "year"))],
)  # fmt: skip
def test_each_repeat_from_its_date_or_from_done(open_view, conn, admin, user, label, stored, source, repeat_from):
    view = open_view(create(conn, user))
    menu(view, REPEAT, source)

    view.press(label)

    assert repeat(admin, view.item_id) == (*stored, repeat_from)


def test_no_longer_repeating(open_view, conn, admin, user):
    view = open_view(create(conn, user))
    menu(view, REPEAT, FROM_DATE)
    view.press("cada semana")

    menu(view, REPEAT)
    view.press(NO_REPEAT)

    assert repeat(admin, view.item_id)[:2] == (None, None)


@pytest.mark.parametrize(
    ("label", "stored"), [("Preguntarme", "ask"), ("Seguir igual", "never"), ("Insistir más", "escalate")]
)
def test_each_way_of_ignoring(open_view, conn, admin, user, label, stored):
    view = open_view(create(conn, user))
    menu(view, IGNORE)

    view.press(label)

    assert follow(admin, view.item_id, "on_ignore") == (stored,)


def test_the_next_reminder_changes(open_view, conn, admin, user):
    view = open_view(items.create(conn, user, NOW, "Foco").item_id)
    before = follow(admin, view.item_id, "next_fire_at")
    menu(view, PACE)

    view.press("cada 7 días")

    assert follow(admin, view.item_id, "next_fire_at") != before


def test_a_changed_file_offers_the_new_choices_and_refuses_an_old_one(
    open_view, conn, admin, user, tmp_path, monkeypatch
):
    view = open_view(create(conn, user))
    menu(view, PACE)
    old = view.data("cada 2 horas")
    changed = tmp_path / "presets.toml"
    changed.write_text('pace = ["6h"]\nrepeat = ["2w"]\n', encoding="utf-8")
    monkeypatch.setattr(view_taps, "PRESETS", changed)

    out = view.send(old)

    assert (out.toast, pace(admin, view.item_id)) == (GONE, (None, None))
    view.press(BACK)
    menu(view, PACE)
    assert view.labels == [["cada 6 horas"], ["Normal"], [BACK]]


def test_a_repeat_an_item_cannot_take_is_gone(open_view, conn, admin, user):
    item_id = create(conn, user)
    view = open_view(item_id)
    menu(view, REPEAT, FROM_DONE)
    choose = view.data("cada mes")
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    ledger.record(conn, user, item_id, NOW, "principal", Decimal(50), "principal:1")

    out = view.send(choose)

    assert (out.toast, repeat(admin, item_id)[:2]) == (GONE, (None, None))


def test_a_closed_item_is_gone(open_view, conn, admin, user):
    view = open_view(create(conn, user))
    menu(view, PACE)
    choose = view.data("cada hora")
    states.done(conn, user, view.item_id, "elsewhere", LATER)

    out = view.send(choose)

    assert (out.toast, pace(admin, view.item_id)) == (GONE, (None, None))


@pytest.mark.parametrize("values", [(callbacks.SET_IGNORE, "often"), (callbacks.SET_REPEAT, "1w", "when")])
def test_a_bad_value_is_gone(open_view, conn, user, values):
    view = open_view(create(conn, user))

    out = view.send(callbacks.pack(callbacks.VIEW_ACT, view.item_id, *values))

    assert (out.toast, out.calls) == (GONE, ())


def turns(admin, item_id):
    return follow(admin, item_id, "turn_days, turn_anchor")


def awaited(admin, item_id):
    return follow(admin, item_id, "waits_for_item_id")[0]


def linked(admin, item_id):
    query = "SELECT item_a, item_b FROM item_link WHERE %s IN (item_a, item_b)"
    return {other for pair in admin.execute(query, [item_id]) for other in pair if other != item_id}


def link_menu(view):
    view.press(EDIT)
    view.press(LINK)


def with_ana(conn, user, item_id):
    person_id = lists.add(conn, user, "person", "Ana")
    items.add_person(conn, user, item_id, NOW, person_id, "with")


def test_turns_on_changed_and_off(open_view, conn, admin, user):
    item_id = create(conn, user)
    with_ana(conn, user, item_id)
    view = open_view(item_id)
    menu(view, TURNS)
    assert view.labels == [["cada 7 días", "cada 14 días"], [NO_TURNS], [BACK]]

    view.press("cada 7 días")
    assert turns(admin, item_id) == (7, LATER.date())
    menu(view, TURNS)
    view.press("cada 14 días")
    assert turns(admin, item_id) == (14, LATER.date())
    menu(view, TURNS)
    view.press(NO_TURNS)
    assert turns(admin, item_id) == (None, None)


def test_the_same_turns_keep_whose_turn_it_is(open_view, conn, admin, user):
    item_id = create(conn, user)
    with_ana(conn, user, item_id)
    follow_up.set_turn(conn, user, item_id, NOW, 7, date(2026, 1, 1))
    view = open_view(item_id)
    menu(view, TURNS)

    view.press("cada 7 días")

    assert turns(admin, item_id) == (7, date(2026, 1, 1))


def test_turns_with_nobody_offer_the_people(open_view, conn, admin, user):
    ana = lists.add(conn, user, "person", "Ana")
    view = open_view(create(conn, user))

    menu(view, TURNS)

    assert view.labels[0] == ["Ana"]
    view.press("Ana")
    query = "SELECT person_id, role FROM item_person WHERE item_id = %s"
    assert admin.execute(query, [view.item_id]).fetchall() == [(ana, "with")]


def test_a_wait_is_set_and_cleared(open_view, conn, admin, user):
    other = create(conn, user, "Cobrar")
    view = open_view(create(conn, user))
    menu(view, WAIT)
    assert view.labels == [["Cobrar"], [NO_WAIT], [BACK]]

    view.press("Cobrar")
    assert awaited(admin, view.item_id) == other
    menu(view, WAIT)
    assert view.labels == [["✓ Cobrar"], [NO_WAIT], [BACK]]
    view.press(NO_WAIT)
    assert awaited(admin, view.item_id) is None


def test_a_wait_that_would_form_a_circle_is_gone(open_view, conn, admin, user):
    other = create(conn, user, "Cobrar")
    view = open_view(create(conn, user))
    follow_up.set_wait(conn, user, other, NOW, view.item_id)
    menu(view, WAIT)

    out = view.press("Cobrar")

    assert (out.toast, awaited(admin, view.item_id)) == (GONE, None)


def test_an_awaited_item_dropped_since_is_gone(open_view, conn, admin, user):
    other = create(conn, user, "Cobrar")
    view = open_view(create(conn, user))
    menu(view, WAIT)
    states.drop(conn, user, other, LATER)

    out = view.press("Cobrar")

    assert (out.toast, awaited(admin, view.item_id)) == (GONE, None)


def test_link_and_unlink_with_a_double_tap(open_view, conn, admin, user):
    other = create(conn, user, "Maleta")
    view = open_view(create(conn, user))
    link_menu(view)
    assert view.labels == [["Maleta"], [BACK]]
    add = view.data("Maleta")

    view.send(add)
    view.send(add)
    assert linked(admin, view.item_id) == {other}

    link_menu(view)
    assert view.labels == [["✓ Maleta · Quitar"], [BACK]]
    remove = view.data("✓ Maleta · Quitar")
    view.send(remove)
    assert linked(admin, view.item_id) == set()
    assert view.send(remove).toast == GONE


def test_a_closed_item_is_listed_first_and_can_be_unlinked(open_view, conn, admin, user):
    create(conn, user, "Abierto")
    closed = create(conn, user, "Cerrado")
    view = open_view(create(conn, user))
    items.link(conn, user, view.item_id, NOW, closed)
    states.done(conn, user, closed, "closed", NOW)
    link_menu(view)
    assert view.labels == [["✓ Cerrado · Quitar"], ["Abierto"], [BACK]]

    view.press("✓ Cerrado · Quitar")

    assert linked(admin, view.item_id) == set()


def test_money_held_for_someone_is_not_offered(open_view, conn, user):
    held = create(conn, user, "Guardado")
    ledger.set_money(conn, user, held, NOW, "held", "PEN")
    ledger.record(conn, user, held, NOW, "principal", Decimal(50), "principal:held")
    view = open_view(create(conn, user))

    menu(view, WAIT)

    assert view.labels == [[NO_WAIT], [BACK]]


@pytest.mark.parametrize("path", [(REMIND, WAIT), (EDIT, LINK)])
def test_two_full_pages(open_view, conn, user, path):
    with as_user(conn, user):
        size = settings.registry.value(conn, user, "list_page_size")
    others = [create(conn, user, f"item {number:02}") for number in range(size + 2)]
    view = open_view(create(conn, user))
    if path[1] == LINK:
        items.link(conn, user, view.item_id, NOW, others[0])
    for label in path:
        view.press(label)

    first = [row[0] for row in view.labels[:size]]
    assert view.labels[size] == [NEXT]
    view.press(NEXT)
    rest = [row[0] for row in view.labels if row[0].startswith(("item", "✓"))]

    assert (len(first), len(rest)) == (size, 2)
    assert not set(first) & set(rest)
    assert [PREVIOUS] in view.labels


@pytest.mark.parametrize(
    "values",
    [(callbacks.SET_TURN, "8"), (callbacks.SET_TURN, "7"), (callbacks.SET_WAIT, "x"), (callbacks.LINK, "x")],
)
def test_a_bad_turn_wait_or_link_is_gone(open_view, conn, user, values):
    view = open_view(create(conn, user))

    out = view.send(callbacks.pack(callbacks.VIEW_ACT, view.item_id, *values))

    assert (out.toast, out.calls) == (GONE, ())


def test_an_ended_wait_on_a_repeating_item_can_be_set_again(open_view, conn, admin, user):
    other = create(conn, user, "Cobrar")
    follow_up.set_repeat(conn, user, other, NOW, 1, "week")
    view = open_view(create(conn, user))
    follow_up.set_wait(conn, user, view.item_id, NOW, other)
    states.done(conn, user, other, "k1", LATER)
    menu(view, WAIT)
    assert view.labels[0] == ["Cobrar"]

    view.press("Cobrar")

    assert follow_up.rhythm(conn, user, view.item_id).awaited_id == other
