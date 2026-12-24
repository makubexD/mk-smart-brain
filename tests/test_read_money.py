from decimal import Decimal

import pytest

from brain.read_money import read

NAMES = ["Ana", "Beto", "Rosa", "mamá"]


def money(text, default="PEN"):
    found = read(text, default, NAMES)
    return found and (str(found.amount), found.currency, found.direction)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("pagarle 900 dólares a Ana", ("900", "USD", "owe")),
        ("Rosa me debe S/ 80", ("80", "PEN", "owed")),
        ("Rosa me debe S/. 80", ("80", "PEN", "owed")),
        ("debo $20", ("20", "USD", "owe")),
        ("tengo 2 mil soles de mamá guardados", ("2000", "PEN", "held")),
        ("adelanté 4 mil soles a Beto", ("4000", "PEN", "advance")),
        ("enviar 150 dólares a Rosa", ("150", "USD", "owe")),
        ("pagar 80 soles de luz", ("80", "PEN", "owe")),
        ("80 soles de luz", ("80", "PEN", None)),
        ("debo 1,400 dólares", ("1400", "USD", "owe")),
        ("debo 50,50 soles", ("50.50", "PEN", "owe")),
        ("debo 1.400,50 soles", ("1400.50", "PEN", "owe")),
        ("debo 2 mil 500 soles", ("2500", "PEN", "owe")),
        ("debo mil soles", ("1000", "PEN", "owe")),
        ("debo 3 mil", ("3000", "PEN", "owe")),
        ("debo 500 a Carla", ("500", "PEN", "owe")),
        ("le debo a Beto 500", ("500", "PEN", "owe")),
        ("debo 500, urgente", ("500", "PEN", "owe")),
        ("debo 500 el viernes", ("500", "PEN", "owe")),
        ("pagarle 500 a fines de mes", ("500", "PEN", "owe")),
        ("Ana me debe 80", ("80", "PEN", "owed")),
        ("guardé 500 de mamá", ("500", "PEN", "held")),
        ("más adelante comprar una silla de 80 soles", ("80", "PEN", None)),
    ],
)
def test_money(text, expected):
    assert money(text) == expected


def test_no_currency_said_takes_the_default():
    assert money("debo 500", default="USD") == ("500", "USD", "owe")


@pytest.mark.parametrize(
    "text",
    [
        "debo llamar al médico",
        "debo terminar el informe",
        "Ana me debe llamar",
        "Ana me debe devolver los 50 soles",
        "guardar los papeles de mamá",
        "tengo que comprar el regalo de mamá",
        "adelanté la reunión con Beto",
        "enviar 2 correos a Ana",
        "mandar 3 fotos a mamá",
        "mandar recordatorio",
        "debo 3 informes a Beto",
        "guardar 3 cajas de mamá",
        "pagar 80",
        "llamar el 15",
        "regar cada 15 días",
        "salir a las 8",
        "debo 0 soles",
        "debo 100000000000000 soles",
        "debo 15/03",
    ],
)
def test_what_is_not_money(text):
    assert read(text, "PEN", NAMES) is None


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("pagarle 900 dólares a Ana", "900 dólares"),
        ("debo S/ 80 de luz", "S/ 80"),
        ("adelanté 4 mil soles a Beto", "4 mil soles"),
    ],
)
def test_the_span_holds_the_amount(text, said):
    found = read(text, "PEN", NAMES)

    assert text[found.start : found.end] == said


def test_the_amount_is_not_shown():
    assert "900" not in repr(read("debo 900 soles", "PEN", NAMES))


def test_a_long_message_is_read():
    assert read("debo 1 x " * 1200, "PEN", NAMES) is None
