"""`/dinero` and `/guardado`."""

import itertools
import uuid
from datetime import timedelta
from decimal import Decimal

import psycopg
import pytest

from brain import items, layout, ledger, lists, screen_text
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures
from test_screens import Send, handlers, send  # noqa: F401  fixtures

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
    assert send("/guardado") == (NOTHING_HELD, [])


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

    assert send("/dinero")[0] == NO_MONEY


def test_held_money_has_a_line_per_person_and_currency(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    ana, beto = person(conn, user, "Ana"), person(conn, user, "Beto")
    money_item(conn, user, "Uno", "held", "200", person_id=ana)
    money_item(conn, user, "Dos", "held", "15", "USD", person_id=ana)
    money_item(conn, user, "Tres", "held", "80", person_id=beto)

    assert send("/guardado")[0] == "Dinero guardado\nAna: 200 soles\nAna: 15 dólares\nBeto: 80 soles"


def test_two_people_with_one_name_have_a_line_each(
    send: Send, conn: psycopg.Connection, admin: psycopg.Connection, user: uuid.UUID
) -> None:
    first, second = person(conn, user, "Ana"), person(conn, user, "Otra")
    admin.execute("UPDATE person SET name = 'Ana' WHERE id = %s", [second])
    money_item(conn, user, "Uno", "held", "1", person_id=first)
    money_item(conn, user, "Dos", "held", "2", person_id=second)

    assert send("/guardado")[0] == "Dinero guardado\nAna: 1 sol\nAna: 2 soles"


def test_held_money_of_nobody_goes_by_title(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    money_item(conn, user, "Junta", "held", "60")
    money_item(conn, user, "Rifa", "held", "10")

    assert send("/guardado")[0] == "Dinero guardado\nJunta: 60 soles\nRifa: 10 soles"


def test_a_held_item_with_no_amount_says_so(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    money_item(conn, user, "Uno", "held", person_id=person(conn, user, "Ana"))

    assert send("/guardado")[0] == "Dinero guardado\nAna: sin monto"


def test_a_held_line_at_zero_shows_zero() -> None:
    text = screen_text.held_screen([screen_text.Held("Ana", "PEN", Decimal(0))])

    assert text == "Dinero guardado\nAna: 0 soles"


def test_many_long_titles_are_cut_and_the_line_stays() -> None:
    text = screen_text.money_screen({("owe", "PEN"): Decimal(1)}, ["😀" * 100] * 200)

    assert layout.fits(text) and text.startswith("Dinero\nDebes: 1 sol\nSin monto: ")
    assert text.endswith("…")


def test_many_held_lines_are_left_out_whole() -> None:
    row = screen_text.Held("😀" * 100, "PEN", Decimal(5))

    text = screen_text.held_screen([row] * 200)

    lines = text.split("\n")[1:]
    assert layout.fits(text) and 0 < len(lines) < 200
    assert set(lines) == {f"{'😀' * 100}: 5 soles"}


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
