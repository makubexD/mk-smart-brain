"""«Avisos» of an item's view: how often it reminds, its repeat and what ignoring leads to."""

from decimal import Decimal

import pytest

from brain import callbacks, items, ledger, states, view_taps
from test_messages import LATER, NOW, admin, conn, create, no_holidays, queue, user  # noqa: F401  fixtures
from test_view_taps import BACK, DATE, DONE, DROP, EDIT, GONE, REMIND, SNOOZE, open_view  # noqa: F401  fixture

PACE, REPEAT, IGNORE = "Cada cuánto", "Repetir", "Si lo ignoro"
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
    assert view.labels == [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND], [BACK]]
    before = view.text

    view.press(REMIND)
    assert (view.text, view.labels) == (before, [[PACE, REPEAT, IGNORE], [BACK]])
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
    assert view.labels == [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND], [BACK]]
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
