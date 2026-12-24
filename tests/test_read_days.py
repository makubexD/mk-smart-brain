from datetime import date

import pytest

from brain import words
from brain.read_dates import days

TODAY = date(2026, 12, 22)  # a Tuesday


def read(text, today=TODAY):
    return [(day.first, day.last) for day in days(text, today)]


def one(first, last=None):
    return [(date.fromisoformat(first), date.fromisoformat(last or first))]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("hoy", one("2026-12-22")),
        ("mañana", one("2026-12-23")),
        ("pasado mañana", one("2026-12-24")),
        ("en 3 días", one("2026-12-25")),
        ("en dos semanas", one("2027-01-05")),
        ("el viernes", one("2026-12-25")),
        ("el próximo viernes", one("2026-12-25")),
        ("el martes", one("2026-12-29")),
        ("el 22", one("2026-12-22")),
        ("el 15", one("2027-01-15")),
        ("15 de marzo", one("2027-03-15")),
        ("15 de marzo de 2028", one("2028-03-15")),
        ("el viernes 15 de enero", one("2027-01-15")),
        ("el lunes 4 de enero", one("2027-01-04")),
        ("a principios de enero", one("2027-01-01", "2027-01-07")),
        ("los primeros días de enero", one("2027-01-01", "2027-01-07")),
        ("mediados de marzo", one("2027-03-12", "2027-03-18")),
        ("a fines de enero", one("2027-01-25", "2027-01-31")),
        ("finales de febrero", one("2027-02-25", "2027-02-28")),
        ("fin de mes", one("2026-12-31")),
        ("fin de año", one("2026-12-31")),
        ("en febrero", one("2027-02-01", "2027-02-28")),
        ("para setiembre", one("2027-09-01", "2027-09-30")),
        ("la cita de febrero", one("2027-02-01", "2027-02-28")),
        ("del 3 al 7 de enero", one("2027-01-03", "2027-01-07")),
        ("del 20 al 26", one("2027-01-20", "2027-01-26")),
        ("del 26 al 3", one("2026-12-26", "2027-01-03")),
        ("Mañana en la mañana", one("2026-12-23")),
    ],
)
def test_a_day_or_range(text, expected):
    assert read(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "en la mañana",
        "de la mañana",
        "por la mañana",
        "esta mañana",
        "cada mañana",
        "en 9999999 días",
        "en " + "9" * 5000 + " días",
        "31 de diciembre de 9999",
        "en marzo de 9999",
        "30 de febrero",
        "el 32",
        "del 7 al 3 de enero",
        "todos los meses",
        "los lunes",
        "cada lunes",
        "febrero",
        "el 15.50",
        "el 155",
    ],
)
def test_what_is_not_a_date(text):
    assert read(text) == []


def test_a_day_of_the_month_skips_the_months_without_it():
    assert read("el 31", date(2027, 4, 2)) == one("2027-05-31")


@pytest.mark.parametrize(
    ("text", "words_read"),
    [
        ("llamar a la clínica a fines de enero", "a fines de enero"),
        ("terminar antes de fin de año", "fin de año"),
        ("enviar antes del 7 de enero", "del 7 de enero"),
        ("Médico El Próximo Viernes, temprano", "El Próximo Viernes"),
        ("vacaciones del 3 al 7", "del 3 al 7"),
    ],
)
def test_the_span_holds_the_words_read(text, words_read):
    [day] = days(text, TODAY)

    assert text[day.start : day.end] == words_read


def test_days_come_in_the_order_of_the_text():
    assert read("el 31 viajo, o mañana") == one("2026-12-31") + one("2026-12-23")


def test_quoted_words_are_masked_before_reading():
    assert read(words.mask("pagar «plan 5 de mayo»")) == []
