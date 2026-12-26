"""Words around a match that change its meaning: they stay in the title."""

import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from brain import read_about
from brain.parse import Known, read

LIMA = ZoneInfo("America/Lima")
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=LIMA)  # a Tuesday
KNOWN = Known(people=[("ana", ["Ana"]), ("beto", ["Beto"]), ("rosa", ["Rosa"]), ("mum", ["mamá"])])


def reading(message):
    return read(message, NOW, LIMA, KNOWN, lambda instant: instant.hour < 7)


def values(message, *kinds):
    return [(part.kind, part.value) for part in reading(message).parts if part.kind in kinds]


def amounts(message):
    return [value["amount"] for _, value in values(message, "amount")]


def people(message):
    return sorted(
        (value.get("name") or "+".join(value["people"]), value["role"])
        for _, value in values(message, "person", "new_person")
    )


@pytest.mark.parametrize(
    "message",
    ["debo cobrarle 200 soles a Beto", "tengo que cobrar 200 soles de Beto", "debo retirar 500 soles del banco"],
)
def test_a_helping_verb_gives_no_direction(message):
    assert [kind for kind, _ in values(message, "money", "direction")] == ["direction"]


@pytest.mark.parametrize(
    "message",
    ["debo pagarle 500 a Beto", "tengo que pagar 80 soles de luz", "debo enviar 50 soles a Rosa"],
)
def test_a_listed_verb_after_a_helping_one_counts(message):
    assert [value["direction"] for _, value in values(message, "money")] == ["owe"]


@pytest.mark.parametrize(
    "message",
    [
        "llamar el 15/03",
        "llamar el 15-03",
        "llamar el 05/03/2027",
        "subir al 20%",
        "subir al 20 %",
        "llamar del 3 al 15/03",
        "llamar el viernes de la próxima semana",
        "pagar el 28 del próximo mes",
        "ver lo del viernes pasado",
        "entregar el 15 de marzo 2028",
        "atender del lunes al viernes",
    ],
)
def test_words_that_are_not_that_day(message):
    assert values(message, "date") == []
    assert reading(message).title == message


@pytest.mark.parametrize("message", ["desfile el 1° de mayo", "desfile el 1º de mayo"])
def test_the_first_of_a_month(message):
    assert [value["first"] for _, value in values(message, "date")] == ["2027-05-01"]


@pytest.mark.parametrize(
    ("message", "kind"),
    [
        ("tomar la pastilla todos los días hasta el 31 de enero", "repeat"),
        ("tomar la pastilla cada 8 horas hasta el 31 de enero", "pace"),
        ("tomar la pastilla cada día hasta las 8 pm", "repeat"),
    ],
)
def test_until_is_no_due_date_of_a_repeat(message, kind):
    assert [found for found, _ in values(message, "date", "repeat", "pace")] == [kind]
    assert "hasta" in reading(message).title


def test_until_is_a_due_date_without_a_repeat():
    assert [value["role"] for _, value in values("terminar hasta el 31 de enero", "date")] == ["due"]


@pytest.mark.parametrize(
    "message",
    [
        "reunión de 3 a 5 pm",
        "reunión de 9 am a 5 pm",
        "taller de las 3 a las 5",
        "invitar a las 3 hermanas de Beto",
    ],
)
def test_a_span_or_a_count_is_no_time(message):
    assert values(message, "date") == []


@pytest.mark.parametrize(
    "message",
    ["pagar cada día 5", "pagar todos los días 15", "pagar los días 15 de cada mes", "correr cada lunes y jueves"],
)
def test_what_is_no_repeat(message):
    assert values(message, "repeat", "date") == []
    assert reading(message).title == message


def test_a_count_after_every_day_keeps_the_repeat():
    assert [kind for kind, _ in values("tomar cada día 5 vasos de agua", "repeat")] == ["repeat"]


@pytest.mark.parametrize(
    ("message", "amount"),
    [
        ("debo 1 200 soles", "1200"),
        ("debo 10 500 soles", "10500"),
        ("debo 1'200 soles", "1200"),
        ("debo pagar el 15 200 soles", "200"),
        ("debo 80 soles 15 de marzo", "80"),
    ],
)
def test_a_whole_amount(message, amount):
    assert amounts(message) == [amount]


@pytest.mark.parametrize("message", ["debo 2 soles 50", "debo 2 soles con 50"])
def test_cents_said_apart_are_not_read(message):
    assert values(message, "amount", "money", "direction") == []


@pytest.mark.parametrize(
    "message",
    ["ya pagué los 200 soles que debo a Ana", "Ana ya no me debe 50 soles"],
)
def test_a_settled_debt_is_no_money(message):
    assert values(message, "amount", "money", "direction") == []


def test_who_is_reminded_of_their_debt_is_both():
    assert people("recordarle a Rosa que me debe 50 soles") == [("rosa", "counterparty"), ("rosa", "for")]


def test_a_longer_unknown_name_is_not_the_known_one():
    assert people("debo 100 soles a Ana María") == [("Ana María", "counterparty")]


@pytest.mark.parametrize("message", ["debo 100 soles a Ana Mañana", "llamar con Ana El viernes"])
def test_a_capitalised_date_word_is_no_second_name(message):
    assert [name for name, _ in people(message)] == ["ana"]


@pytest.mark.parametrize(
    "message",
    [
        "comprar pan, no es urgente",
        "comprar pan, no urgente",
        "comprar pan, nada urgente",
        "comprar pan sin ser urgente",
    ],
)
def test_not_urgent(message):
    assert values(message, "urgent") == []
    assert reading(message).title == message


def test_a_lower_case_word_with_no_role_is_no_counterparty():
    assert people("comprar tela rosa por 20 soles") == []


@pytest.mark.parametrize(
    ("message", "name"),
    [("rosa me debe 20 soles", "rosa"), ("debo 50 soles a mamá", "mum"), ("guardé 500 de mamá", "mum")],
)
def test_a_lower_case_name_with_its_words_is_the_counterparty(message, name):
    assert people(message) == [(name, "counterparty")]


def test_a_long_day_off_is_read_in_time():
    message = "vacaciones x" + " " * 9986 + "x"

    started = time.perf_counter()
    read_about.read(message)

    assert time.perf_counter() - started < 0.1


def test_a_day_off_keeps_its_days_without_the_last_marks():
    assert read_about.read("vacaciones del 3 al 7 !").days == "del 3 al 7"
