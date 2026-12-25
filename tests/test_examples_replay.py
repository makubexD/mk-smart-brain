"""The owner's examples 1 to 8 (P1 to P8 of spec-capture.md), and P10: typed, confirmed by their buttons, and run
forward to the first reminder. The instants are the specs', with no holidays: 1 January is a working Friday.
"""

from datetime import date, datetime
from decimal import Decimal

import pytest

from brain import follow_up, items, ledger, lists
from brain.db.session import as_user
from conftest import connect
from test_sender import database, settings, slept  # noqa: F401  fixtures
from test_telegram_acceptance import button, keyboard_of, sent_texts, world  # noqa: F401  fixtures
from test_ticker import LIMA, no_holidays  # noqa: F401  fixture

PAY = "Cobrar sueldo"
# Far more passes than any of the examples needs.
PASSES = 300


def at(year, month, day, hour):
    return datetime(year, month, day, hour, tzinfo=LIMA)


# A Tuesday.
START = at(2026, 12, 22, 12)


@pytest.fixture
def home(world, database):  # noqa: F811
    """The world at the start, with the people, the project and the pay item of `test_capture_acceptance`."""
    world.clock.set(START)
    with connect(database, "app") as conn:
        lists.seed_categories(conn, world.user, START)
        for name in ("Ana", "Beto", "Rosa", "mamá"):
            lists.add(conn, world.user, "person", name)
        lists.add(conn, world.user, "project", "remodelación")
        pay = items.create(conn, world.user, START, PAY).item_id
        follow_up.set_repeat(conn, world.user, pay, START, 1, "month")
    return world


def typed(home, message):
    """Type a message and give back the buttons of its reply."""
    [reply] = [params for method, params in home.write(message) if method == "sendMessage"]
    return keyboard_of(reply)


def captured(home):
    """The id and title of the item the message made."""
    [row] = home.rows("SELECT id, title FROM item WHERE user_id = %s AND title <> %s", [home.user, PAY])
    return row


def next_fire(home, title):
    query = (
        "SELECT f.next_fire_at FROM follow_up AS f JOIN item AS i ON i.id = f.item_id"
        " WHERE i.user_id = %s AND i.title = %s"
    )
    [(found,)] = home.rows(query, [home.user, title])
    return found


def first_message(home, title):
    """Run from instant to instant until a message names the item: when, its chat id and its buttons."""
    for _ in range(PASSES):
        [(due,)] = home.rows("SELECT min(next_fire_at) FROM follow_up WHERE user_id = %s", [home.user])
        for message_id, params in home.run_at(due):
            if title in params["text"]:
                return due.astimezone(LIMA), message_id, keyboard_of(params)
    pytest.fail("no reminder")


def tick(home, title, message_id, keyboard):
    """Tap ✓ of the item, alone in the message or among others."""
    ticks = [each for row in keyboard for each in row if each["text"].startswith("✓")]
    if len(ticks) > 1:
        ticks = [each for each in ticks if title[:10] in each["text"]]
    [found] = ticks
    home.tap(found["callback_data"], message_id, keyboard)


def money_of(home, database, item_id):  # noqa: F811
    with connect(database, "app") as conn, as_user(conn, home.user):
        record = ledger.balance_in(conn, home.user, item_id)
    return record.outstanding, record.currency


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # Office: the lunch block of the first `on` day, a Monday.
        ("llamar a la clínica a fines de enero para la cita de febrero", at(2027, 1, 25, 13)),
        # `due` only: 3 days before (F4), a Monday, after work.
        ("terminar las facturas antes de fin de año, en las noches", at(2026, 12, 28, 18)),
        # An `on` range with no `start`: its first day, a working Friday, after work.
        ("ir al seguro con Ana los primeros días de enero", at(2027, 1, 1, 18)),
    ],
    ids=["P1", "P2", "P7"],
)
def test_a_dated_message_reminds_at_its_first_instant(home, message, expected):
    typed(home, message)
    _, title = captured(home)

    when, _, _ = first_message(home, title)

    assert when == expected


def test_p3_money_owed_reminds_from_its_start_day(home, database):  # noqa: F811
    keyboard = typed(home, "pagarle 900 dólares a Ana antes del 7 de enero, recuérdame desde el 5")
    home.tap(button(keyboard, "Confirmar monto"), 1)
    item_id, title = captured(home)

    when, _, _ = first_message(home, title)

    assert when == at(2027, 1, 5, 18)
    assert money_of(home, database, item_id) == (Decimal(900), "USD")


def test_p4_waits_for_the_pay_to_be_done(home):
    keyboard = typed(home, "cuando me paguen enviar 150 dólares a Rosa")
    home.tap(button(keyboard, "Confirmar monto"), 1)
    _, title = captured(home)
    assert next_fire(home, title) is None

    _, message_id, shown = first_message(home, PAY)
    assert next_fire(home, title) is None

    # Ticked in work hours: the wait ends and the next allowed instant of a free item is that evening.
    home.clock.set(at(2026, 12, 23, 12))
    tick(home, PAY, message_id, shown)
    when, _, _ = first_message(home, title)

    assert when == at(2026, 12, 23, 18)


def test_p5_the_trip_is_saved_and_reminded_from_its_notice(home):
    keyboard = typed(home, "el 31 viajo, recuérdame 5 días antes que Ana me debe devolver la maleta")
    home.tap(button(keyboard, "Fecha de regreso"), 1)
    home.write("el 5 de enero", to=home.question())
    _, title = captured(home)

    when, _, _ = first_message(home, title)

    query = "SELECT first_day, last_day FROM trip WHERE user_id = %s"
    assert home.rows(query, [home.user]) == [(date(2026, 12, 31), date(2027, 1, 5))]
    # A Saturday: a free item speaks at 9:00.
    assert when == at(2026, 12, 26, 9)


def test_p6_money_held_never_reminds_and_is_shown(home, database):  # noqa: F811
    keyboard = typed(home, "tengo 2 mil soles de mamá guardados")
    home.tap(button(keyboard, "Confirmar monto"), 1)
    item_id, title = captured(home)

    assert next_fire(home, title) is None
    assert money_of(home, database, item_id) == (Decimal(2000), "PEN")
    assert sent_texts(home.write("/guardado")) == ["Dinero guardado\n1. mamá: 2000 soles"]
    assert sent_texts(home.write("¿cuánto le guardo a mamá?")) == ["2000 soles"]
    assert captured(home) == (item_id, title)


def test_p8_a_tick_moves_the_next_one_15_days_on(home):
    typed(home, "comprar flores para Ana cada 15 días")
    _, title = captured(home)
    when, message_id, shown = first_message(home, title)
    assert when == at(2026, 12, 22, 18)

    tick(home, title, message_id, shown)

    assert next_fire(home, title).astimezone(LIMA) == at(2027, 1, 6, 18)


def test_p10_money_advanced_never_reminds(home):
    keyboard = typed(home, "adelanté 4 mil soles a Beto de la remodelación")
    home.tap(button(keyboard, "Confirmar monto"), 1)
    _, title = captured(home)

    assert next_fire(home, title) is None
