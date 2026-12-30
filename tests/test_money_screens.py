"""`/dinero` and `/guardado`."""

import itertools
import uuid
from datetime import timedelta
from decimal import Decimal

import psycopg
import pytest

from brain import callbacks, capture, items, layout, ledger, lists, screen_text
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures
from test_screens import Send, data_of, edited, handlers, page_size, send, tap  # noqa: F401  fixtures

NO_MONEY = "Dinero\nNo hay dinero pendiente"
NOTHING_HELD = "Dinero guardado\nNo guardas dinero de nadie"
# The screens list the oldest first, so each item is written a minute after the one before.
_minutes: itertools.count = itertools.count()


def money_item(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    title: str,
    direction: str,
    amount: str | None = None,
    currency: str = "PEN",
    person_id: uuid.UUID | None = None,
) -> uuid.UUID:
    people = [(person_id, "counterparty")] if person_id else []
    created = NOW + timedelta(minutes=next(_minutes))
    item_id = items.create(conn, user_id, created, title, people=people).item_id
    ledger.set_money(conn, user_id, item_id, created, direction, currency)
    if amount is not None:
        ledger.record(conn, user_id, item_id, created, "principal", Decimal(amount), f"test:{item_id}")
    return item_id


def person(conn: psycopg.Connection, user_id: uuid.UUID, name: str) -> uuid.UUID:
    return lists.add(conn, user_id, "person", name)


def test_nothing_says_so_on_both_screens(send: Send) -> None:
    assert send("/dinero") == (NO_MONEY, [])
    text, keyboard = send("/guardado")
    assert (text, [[button["text"] for button in row] for row in keyboard]) == (NOTHING_HELD, [["Nuevo…"]])


def test_each_number_opens_its_item_and_volver_returns_to_the_page(
    send: Send, tap, conn: psycopg.Connection, user: uuid.UUID
) -> None:
    page_size(conn, user, 1)
    money_item(conn, user, "Junta", "held", "60")
    money_item(conn, user, "Rifa", "held", "10")

    text, keyboard = send("/guardado")

    assert text == "Dinero guardado (1 de 2)\n1. Junta: 60 soles"
    second = edited(tap(data_of(keyboard, "Siguiente ›")))
    assert second[0] == "Dinero guardado (2 de 2)\n1. Rifa: 10 soles"
    view, buttons = edited(tap(data_of(second[1], "1")))
    assert view.startswith("Rifa")
    assert edited(tap(data_of(buttons, "‹ Volver"))) == second


def test_the_sums_go_by_direction_and_currency(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    money_item(conn, user, "Uno", "owed", "20")
    money_item(conn, user, "Dos", "owe", "30", "USD")
    money_item(conn, user, "Tres", "owe", "50")
    money_item(conn, user, "Cuatro", "owe", "5.50")

    assert send("/dinero")[0] == "Dinero\nDebes: 55.50 soles, 30 dólares\nTe deben: 20 soles"


def test_only_missing_amounts_names_the_items(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    money_item(conn, user, "Luz", "owe")
    money_item(conn, user, "Agua\ndel mes", "owed")

    assert send("/dinero")[0] == "Dinero\nSin monto: Luz, Agua del mes"


def test_missing_amounts_go_under_the_sums(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    money_item(conn, user, "Luz", "owe")
    money_item(conn, user, "Cuota", "owe", "10")

    assert send("/dinero")[0] == "Dinero\nDebes: 10 soles\nSin monto: Luz"


def test_an_advance_is_in_dinero_and_not_in_guardado(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    money_item(conn, user, "Adelanto", "advance", "40")

    assert send("/dinero")[0] == "Dinero\nAdelantaste: 40 soles"
    assert send("/guardado")[0] == NOTHING_HELD


def test_held_money_is_not_in_dinero(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    money_item(conn, user, "Con monto", "held", "100", person_id=person(conn, user, "Ana"))
    money_item(conn, user, "Sin monto aún", "held", person_id=person(conn, user, "Beto"))

    assert send("/dinero")[0] == "Dinero\nGuardo de Ana: 100 soles\nGuardo de Beto: sin monto"


def test_held_money_has_a_line_per_person_and_currency(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    ana, beto = person(conn, user, "Ana"), person(conn, user, "Beto")
    money_item(conn, user, "Uno", "held", "200", person_id=ana)
    money_item(conn, user, "Dos", "held", "15", "USD", person_id=ana)
    money_item(conn, user, "Tres", "held", "80", person_id=beto)

    assert send("/guardado")[0] == "Dinero guardado\n1. Ana: 200 soles\n2. Ana: 15 dólares\n3. Beto: 80 soles"


def test_two_people_with_one_name_have_a_line_each(
    send: Send, conn: psycopg.Connection, admin: psycopg.Connection, user: uuid.UUID
) -> None:
    first, second = person(conn, user, "Ana"), person(conn, user, "Otra")
    admin.execute("UPDATE person SET name = 'Ana' WHERE id = %s", [second])
    money_item(conn, user, "Uno", "held", "1", person_id=first)
    money_item(conn, user, "Dos", "held", "2", person_id=second)

    assert send("/guardado")[0] == "Dinero guardado\n1. Ana: 1 sol\n2. Ana: 2 soles"


def test_held_money_of_nobody_goes_by_title(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    money_item(conn, user, "Junta", "held", "60")
    money_item(conn, user, "Rifa", "held", "10")

    assert send("/guardado")[0] == "Dinero guardado\n1. Junta: 60 soles\n2. Rifa: 10 soles"


def test_a_held_item_with_no_amount_says_so(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    money_item(conn, user, "Uno", "held", person_id=person(conn, user, "Ana"))

    assert send("/guardado")[0] == "Dinero guardado\n1. Ana: sin monto"


def captured_amount(conn: psycopg.Connection, user_id: uuid.UUID, message: str, message_id: int) -> uuid.UUID:
    """Sends the message; the id of the part that offers its amount."""
    result = capture.capture(conn, user_id, NOW, message, "telegram", message_id)
    [part] = [each for each in result.parts if each.kind == "amount"]
    return part.id


def test_an_amount_not_confirmed_says_so_until_tapped(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    person(conn, user, "Mamá")
    part_id = captured_amount(conn, user, "guardé 3000 soles de mi mamá", 1)

    assert send("/guardado")[0] == "Dinero guardado\n1. Mamá: 3000 soles, sin confirmar"

    capture.confirm_part(conn, user, part_id, NOW)

    assert send("/guardado")[0] == "Dinero guardado\n1. Mamá: 3000 soles"


def test_a_second_deposit_not_tapped_leaves_the_confirmed_sum(
    send: Send, conn: psycopg.Connection, user: uuid.UUID
) -> None:
    person(conn, user, "Mamá")
    capture.confirm_part(conn, user, captured_amount(conn, user, "guardé 800 soles de mi mamá", 1), NOW)
    second = capture.capture(conn, user, NOW, "guardé 500 soles de mi mamá", "telegram", 2)
    assert [part.kind for part in second.parts] == ["deposit"]

    assert send("/guardado")[0] == "Dinero guardado\n1. Mamá: 800 soles"


def test_dinero_lists_the_money_kept_under_the_sums(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    money_item(conn, user, "Cuota", "owe", "50")
    money_item(conn, user, "Uno", "held", "800", person_id=person(conn, user, "Mamá"))

    assert send("/dinero")[0] == "Dinero\nDebes: 50 soles\nGuardo de Mamá: 800 soles"


def test_dinero_has_a_kept_line_per_person_and_currency(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    mama = person(conn, user, "Mamá")
    money_item(conn, user, "Uno", "held", "800", person_id=mama)
    money_item(conn, user, "Dos", "held", "100", "USD", person_id=mama)
    money_item(conn, user, "Tres", "held", "20", person_id=person(conn, user, "Ana"))

    assert send("/dinero")[0] == (
        "Dinero\nGuardo de Mamá: 800 soles\nGuardo de Mamá: 100 dólares\nGuardo de Ana: 20 soles"
    )


def test_dinero_says_a_kept_amount_is_not_confirmed(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    person(conn, user, "Mamá")
    captured_amount(conn, user, "guardé 3000 soles de mi mamá", 1)

    assert send("/dinero")[0] == "Dinero\nGuardo de Mamá: 3000 soles, sin confirmar"


def held_row(amount: Decimal | None, name: str = "Ana") -> screen_text.Held:
    return screen_text.Held(uuid.uuid4(), name, "PEN", amount)


def test_a_kept_amount_of_zero_is_not_in_dinero() -> None:
    assert screen_text.money_screen({}, [], held=[held_row(Decimal(0))]) == NO_MONEY


def test_kept_lines_that_do_not_fit_are_left_out() -> None:
    text = screen_text.money_screen({}, [], held=[held_row(Decimal(5), "😀" * 100)] * 200)

    assert layout.fits(text) and text.startswith("Dinero\nGuardo de ") and text.endswith("5 soles\n…")


def test_the_kept_line_stays_beside_long_titles() -> None:
    text = screen_text.money_screen({}, ["😀" * 100] * 200, held=[held_row(None)])

    assert layout.fits(text) and text.startswith("Dinero\nSin monto: ")
    assert text.endswith("…\nGuardo de Ana: sin monto")


def test_the_kept_line_stays_beside_many_unconfirmed_titles() -> None:
    unconfirmed = [("😀" * 100, "900 dólares")] * 200

    text = screen_text.money_screen({}, ["Luz"], unconfirmed, [held_row(Decimal(5))])

    assert layout.fits(text) and text.startswith("Dinero\nSin confirmar: ")
    assert text.endswith("\nGuardo de Ana: 5 soles")


def test_a_held_line_at_zero_shows_zero() -> None:
    row = screen_text.Held(uuid.uuid4(), "Ana", "PEN", Decimal(0))

    text, _ = screen_text.held_screen([row], screen_text.Page(1, 1, 0))

    assert text == "Dinero guardado\n1. Ana: 0 soles"


def test_many_long_titles_are_cut_and_the_line_stays() -> None:
    text = screen_text.money_screen({("owe", "PEN"): Decimal(1)}, ["😀" * 100] * 200)

    assert layout.fits(text) and text.startswith("Dinero\nDebes: 1 sol\nSin monto: ")
    assert text.endswith("…")


def test_long_names_are_cut_and_every_held_row_stays() -> None:
    row = screen_text.Held(uuid.uuid4(), "😀" * 100, "PEN", Decimal(5))

    text, keyboard = screen_text.held_screen([row] * 20, screen_text.Page(1, 1, 0))

    assert layout.fits(text) and len(text.split("\n")) == 21
    assert len([button for each in keyboard for button in each]) == 21


def test_a_returned_advance_leaves_no_zero_line(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    item_id = money_item(conn, user, "Adelanto", "advance", "40")
    ledger.record(conn, user, item_id, NOW + timedelta(days=1), "repayment", Decimal(40), f"test:back:{item_id}")

    assert send("/dinero")[0] == NO_MONEY


def test_long_titles_are_cut_in_few_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    say = screen_text.say
    monkeypatch.setattr(screen_text, "say", lambda name, /, **values: calls.append(name) or say(name, **values))

    text = screen_text.money_screen({}, ["😀" * 2000, "😀" * 2000])

    assert layout.fits(text)
    assert not layout.fits(text + "😀")
    assert calls.count("no_amount") <= 20


def held_item(conn: psycopg.Connection, user_id: uuid.UUID, title: str, person_id: uuid.UUID) -> uuid.UUID:
    return money_item(conn, user_id, title, "held", "100", person_id=person_id)


def test_a_held_view_closes_instead_of_doing(send: Send, tap, conn: psycopg.Connection, user: uuid.UUID) -> None:
    money_item(conn, user, "Junta", "held")
    _, keyboard = send("/guardado")

    _, buttons = edited(tap(data_of(keyboard, "1")))

    labels = [button["text"] for row in buttons for button in row]
    assert "Cerrar" in labels and "✓ Hecho" not in labels


def test_a_held_item_with_money_left_asks_before_closing(
    send: Send, tap, conn: psycopg.Connection, user: uuid.UUID
) -> None:
    held_item(conn, user, "Junta", person(conn, user, "Ana"))
    _, keyboard = send("/guardado")
    _, buttons = edited(tap(data_of(keyboard, "1")))

    out = tap(data_of(buttons, "Cerrar"))

    labels = [b["text"] for call in out.calls for row in call.params["reply_markup"]["inline_keyboard"] for b in row]
    assert {"Devolví", "No cerrar"} <= set(labels)


def test_a_held_item_is_closed_at_zero_and_the_close_undone(
    send: Send, tap, conn: psycopg.Connection, user: uuid.UUID
) -> None:
    item_id = held_item(conn, user, "Junta", person(conn, user, "Ana"))
    ledger.record(conn, user, item_id, NOW + timedelta(days=1), "repayment", Decimal(100), f"test:back:{item_id}")
    text, keyboard = send("/guardado")
    assert text == "Dinero guardado\n1. Ana: 0 soles"
    _, buttons = edited(tap(data_of(keyboard, "1")))

    _, closed = edited(tap(data_of(buttons, "Cerrar")))

    assert send("/guardado")[0] == NOTHING_HELD
    edited(tap(data_of(closed, "Deshacer")))
    assert send("/guardado")[0] == text


def closed_with_another_open(send: Send, tap, conn: psycopg.Connection, user: uuid.UUID) -> list:
    """The buttons of a closed held item whose person has another one open since."""
    ana = person(conn, user, "Ana")
    first = held_item(conn, user, "Uno", ana)
    ledger.record(conn, user, first, NOW + timedelta(days=1), "repayment", Decimal(100), f"test:back:{first}")
    _, keyboard = send("/guardado")
    _, buttons = edited(tap(data_of(keyboard, "1")))
    _, closed = edited(tap(data_of(buttons, "Cerrar")))
    held_item(conn, user, "Dos", ana)
    return closed


def test_an_undo_of_a_close_says_who_holds_the_money(
    send: Send, tap, conn: psycopg.Connection, user: uuid.UUID
) -> None:
    closed = closed_with_another_open(send, tap, conn, user)

    out = tap(data_of(closed, "Deshacer"))

    [said] = [call for call in out.calls if call.method == "sendMessage"]
    assert said.params["text"] == "Ya guardas dinero de Ana en «Dos»"
    assert send("/guardado")[0] == "Dinero guardado\n1. Ana: 100 soles"


def test_the_undo_of_a_notice_keeps_its_button_when_refused(
    send: Send, tap, conn: psycopg.Connection, admin: psycopg.Connection, user: uuid.UUID
) -> None:
    closed_with_another_open(send, tap, conn, user)
    query = "SELECT item_id, id FROM completion WHERE user_id = %s AND undone_at IS NULL"
    [(item_id, completion_id)] = admin.execute(query, [user]).fetchall()

    out = tap(callbacks.pack(callbacks.UNDO_DONE, item_id, completion_id))

    assert out.toast is None
    assert [call.method for call in out.calls] == ["sendMessage"]
    assert out.calls[0].params["text"] == "Ya guardas dinero de Ana en «Dos»"


def captured(conn: psycopg.Connection, user_id: uuid.UUID, message: str, message_id: int = 1) -> capture.Captured:
    return capture.capture(conn, user_id, NOW, message, "telegram", message_id)


def amount_part(result: capture.Captured) -> uuid.UUID:
    [part] = [each for each in result.parts if each.kind == "amount"]
    return part.id


UNCONFIRMED = "Dinero\nSin confirmar: pagarle a Ana (900 dólares)"


@pytest.fixture
def owed_to_ana(conn: psycopg.Connection, user: uuid.UUID) -> capture.Captured:
    person(conn, user, "Ana")
    return captured(conn, user, "pagarle 900 dólares a Ana")


def test_an_amount_not_tapped_is_named_as_unconfirmed(send: Send, owed_to_ana: capture.Captured) -> None:
    assert send("/dinero")[0] == UNCONFIRMED


def test_the_unconfirmed_sum_is_in_the_currency_of_the_record(
    send: Send, conn: psycopg.Connection, user: uuid.UUID, owed_to_ana: capture.Captured
) -> None:
    ledger.set_money(conn, user, owed_to_ana.item_id, NOW, "owe", "PEN")

    assert send("/dinero")[0] == "Dinero\nSin confirmar: pagarle a Ana (900 soles)"


def test_a_tapped_amount_counts_as_owed(
    send: Send, conn: psycopg.Connection, user: uuid.UUID, owed_to_ana: capture.Captured
) -> None:
    capture.confirm_part(conn, user, amount_part(owed_to_ana), NOW)

    assert send("/dinero")[0] == "Dinero\nDebes: 900 dólares"


def test_a_removed_amount_goes_under_sin_monto(
    send: Send, conn: psycopg.Connection, user: uuid.UUID, owed_to_ana: capture.Captured
) -> None:
    capture.remove_part(conn, user, amount_part(owed_to_ana), NOW)

    assert send("/dinero")[0] == "Dinero\nSin monto: pagarle 900 dólares a Ana"


def test_unconfirmed_and_missing_amounts_have_a_line_each(
    send: Send, conn: psycopg.Connection, user: uuid.UUID, owed_to_ana: capture.Captured
) -> None:
    money_item(conn, user, "Luz", "owe")
    money_item(conn, user, "Cuota", "owe", "10")

    assert send("/dinero")[0] == ("Dinero\nDebes: 10 soles\nSin confirmar: pagarle a Ana (900 dólares)\nSin monto: Luz")


def test_both_long_lines_fit_and_no_sum_is_cut() -> None:
    unconfirmed = [("😀" * 100, "900 dólares")] * 200

    text = screen_text.money_screen({("owe", "PEN"): Decimal(1)}, ["😀" * 100] * 200, unconfirmed)

    assert layout.fits(text)
    _, _, waiting, missing = text.split("\n")
    shown = waiting.removeprefix("Sin confirmar: ").split(", ")
    assert shown[0] and all(each == "…" or each.endswith(" (900 dólares)") for each in shown)
    assert missing.startswith("Sin monto: ") and missing.endswith("…")


def test_one_title_longer_than_the_message_is_cut_before_its_sum() -> None:
    text = screen_text.money_screen({}, [], [("😀" * 5000, "900 dólares"), ("Otra", "1 sol")])

    assert layout.fits(text)
    assert text.startswith("Dinero\nSin confirmar: 😀") and text.endswith("… (900 dólares), Otra (1 sol)")


def test_titles_are_shortened_before_any_sum_is_left_out() -> None:
    text = screen_text.money_screen({}, ["Luz"], [("😀" * 100, "900 dólares")] * 45)

    assert layout.fits(text) and text.count("(900 dólares)") == 45
    assert text.endswith("\nSin monto: Luz")
