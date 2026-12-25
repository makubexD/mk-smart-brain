"""The owner's examples 1 to 17 (P1 to P17 of spec-capture.md): typed, confirmed by their buttons, and run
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
# The morning check names items too, and is no reminder.
CHECK = "Ayer quedó pendiente"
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
            if title in params["text"] and not params["text"].startswith(CHECK):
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


def view(home, title):
    """The text of the item's view, opened by its number in «Pendientes»."""
    [listed] = [params for method, params in home.write("/pendientes") if method == "sendMessage"]
    [number] = [line.split(".")[0] for line in listed["text"].splitlines() if f". {title}" in line]
    _, calls = home.tap(button(keyboard_of(listed), number), 1)
    [shown] = [params["text"] for method, params in calls if method == "editMessageText"]
    return shown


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


def test_p9_reminds_in_a_week_and_shows_the_project(home):
    typed(home, "recordarle a Beto que revisemos los colores de la remodelación")
    _, title = captured(home)

    when, _, _ = first_message(home, title)

    # No date, not urgent: 7 days after it was added (F3), after work.
    assert when == at(2026, 12, 29, 18)
    assert "remodelación" in view(home, title)


def test_p10_money_advanced_is_recorded_and_never_reminds(home, database):  # noqa: F811
    keyboard = typed(home, "adelanté 4 mil soles a Beto de la remodelación")
    home.tap(button(keyboard, "Confirmar monto"), 1)
    item_id, title = captured(home)

    assert next_fire(home, title) is None
    assert money_of(home, database, item_id) == (Decimal(4000), "PEN")
    assert "4000 soles" in view(home, title)


def test_p11_reminds_each_hour_and_never_in_sleep(home):
    typed(home, "arreglar el foco, recuérdame a diario cada hora hasta que lo haga")
    _, title = captured(home)

    times = [first_message(home, title)[0] for _ in range(5)]

    # A free item: each hour until sleep at 22:00, and next after work.
    assert times == [*(at(2026, 12, 22, hour) for hour in (18, 19, 20, 21)), at(2026, 12, 23, 18)]


def test_p12_money_owed_reminds_before_it_is_due(home):
    keyboard = typed(home, "Rosa me debe 80 soles, a más tardar fin de mes")
    home.tap(button(keyboard, "Confirmar monto"), 1)
    _, title = captured(home)
    assert "Rosa" in view(home, title)
    [said] = sent_texts(home.write("/dinero"))
    assert "Te deben: 80 soles" in said

    when, _, _ = first_message(home, title)

    # `due` only: 3 days before (F4).
    assert when == at(2026, 12, 28, 18)


def test_p13_a_daily_work_item_reminds_in_work_hours(home):
    typed(home, "revisar los objetivos del trabajo todos los días")
    _, title = captured(home)
    when, message_id, shown = first_message(home, title)
    # Added at noon of a working day.
    assert when == at(2026, 12, 22, 12)

    tick(home, title, message_id, shown)
    when, _, _ = first_message(home, title)

    assert when == at(2026, 12, 23, 9)


def test_p14_reminds_two_days_after_it_is_done(home):
    typed(home, "escribir a mamá al menos cada 2 o 3 días")
    _, title = captured(home)
    _, message_id, shown = first_message(home, title)

    tick(home, title, message_id, shown)
    when, _, _ = first_message(home, title)

    # Done on the 22nd: it starts 2 days later (F6).
    assert when == at(2026, 12, 24, 18)


def test_p15_a_turn_speaks_once_in_each_of_its_weeks(home):
    typed(home, "esta semana me toca el arenero, la próxima a Ana")
    _, title = captured(home)

    times = [first_message(home, title)[0] for _ in range(3)]

    # This week, then each other Monday (F7): nothing from 28 December to 3 January.
    assert times == [at(2026, 12, 22, 18), at(2027, 1, 4, 18), at(2027, 1, 18, 18)]


def test_p16_an_urgent_item_reminds_today(home):
    typed(home, "comprar pan")
    typed(home, "comprar arena lo antes posible")

    when, _, _ = first_message(home, "comprar arena")

    # Urgent: already at lunch (D1).
    assert when == at(2026, 12, 22, 13)
    assert when < next_fire(home, "comprar pan")


def test_p17_keeps_reminding_until_it_is_done(home):
    typed(home, "preguntar a Beto cómo quedó el estudio")
    _, title = captured(home)

    first, _, _ = first_message(home, title)
    second, message_id, shown = first_message(home, title)

    # Weekly: ignored, its pace is slower than daily.
    assert [first, second] == [at(2026, 12, 29, 18), at(2027, 1, 5, 18)]
    tick(home, title, message_id, shown)
    assert next_fire(home, title) is None
