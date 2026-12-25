from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from brain import read_answers

ZONE = ZoneInfo("America/Lima")
NOW = datetime(2026, 1, 5, 10, 0, tzinfo=ZONE)  # a Monday


def day(text):
    return read_answers.day(text, NOW, ZONE, lambda instant: False)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("mañana", date(2026, 1, 6)),
        ("Mañana.", date(2026, 1, 6)),
        ("el viernes", date(2026, 1, 9)),
        ("viernes", date(2026, 1, 9)),
        ("para el viernes", date(2026, 1, 9)),
        ("12 ene", date(2026, 1, 12)),
        ("12 enero", date(2026, 1, 12)),
        ("el 12", date(2026, 1, 12)),
    ],
)
def test_one_day_is_read(text, expected):
    assert day(text) == expected


@pytest.mark.parametrize(
    "text", ["mañana a las 5", "del 3 al 5", "mañana compro pan", "quizás", "", "32 ene", "12 ene 5"]
)
def test_anything_else_is_no_day(text):
    assert day(text) is None


@pytest.mark.parametrize(
    "text, expected",
    [
        ("120", (Decimal("120"), None)),
        ("120.", (Decimal("120"), None)),
        ("120.50", (Decimal("120.50"), None)),
        ("120 soles", (Decimal("120"), "PEN")),
        ("120 soles.", (Decimal("120"), "PEN")),
        ("$20", (Decimal("20"), "USD")),
    ],
)
def test_one_amount_is_read(text, expected):
    assert read_answers.amount(text) == expected


@pytest.mark.parametrize("text", ["0", "mil cosas", "pagué 120", ""])
def test_anything_else_is_no_amount(text):
    assert read_answers.amount(text) is None


@pytest.mark.parametrize(
    "text, expected", [("15", 15), ("el 15", 15), ("0", None), ("32", None), ("quince de marzo", None)]
)
def test_a_day_of_the_month(text, expected):
    assert read_answers.day_of_month(text) == expected


@pytest.mark.parametrize("text", ["Hecho.", "ya esta", "LISTO", "¡Ya está!"])
def test_a_done_word(text):
    assert read_answers.is_done(text)


@pytest.mark.parametrize("text", ["no está hecho", "listo mañana", ""])
def test_other_words_are_not_done(text):
    assert not read_answers.is_done(text)


@pytest.mark.parametrize(
    "text, kind, expected",
    [
        ("23 a 7", "sleep", (time(23), time(7))),
        ("de 8 a 5", "work", (time(8), time(17))),
        ("de 11 a 7", "sleep", (time(11), time(7))),
        ("13:30 a 14:15", "lunch", (time(13, 30), time(14, 15))),
        ("1 a 2", "lunch", (time(13), time(14))),
        ("de 8 a 8", "work", (time(8), time(20))),
        ("9:00-18:00", "work", (time(9), time(18))),
        ("9 a 0", "work", (time(9), time(0))),
        ("de 8 a 8", "sleep", None),
        ("9", "work", None),
        ("25 a 3", "work", None),
        ("hola", "sleep", None),
    ],
)
def test_a_range_of_hours(text, kind, expected):
    assert read_answers.hours(text, kind) == expected


TUESDAY = datetime(2026, 12, 22, 10, 0, tzinfo=ZONE)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("del 24 al 26 de diciembre", (date(2026, 12, 24), date(2026, 12, 26))),
        ("el viernes", (date(2026, 12, 25), date(2026, 12, 25))),
        ("mañana", (date(2026, 12, 23), date(2026, 12, 23))),
        ("del 28 de diciembre al 2 de enero", (date(2026, 12, 28), date(2027, 1, 2))),
        ("10 al 15 de marzo", (date(2027, 3, 10), date(2027, 3, 15))),
        ("del 20 al 26 de diciembre", (date(2026, 12, 20), date(2026, 12, 26))),
        ("del 20 al 26", (date(2026, 12, 20), date(2026, 12, 26))),
        ("24 al 26 dic", (date(2026, 12, 24), date(2026, 12, 26))),
        ("del 1 al 3 de marzo de 2026", (date(2026, 3, 1), date(2026, 3, 3))),
        ("vacaciones", None),
        ("ayer", None),
        ("del 26 al 24 de diciembre", None),
        ("del 2 de marzo al 1 de febrero", None),
        ("del 30 al 31 de febrero", None),
        ("mañana a las 5", None),
        ("del 24 al 26 de diciembre me voy", None),
        ("hasta el 5 de enero", None),
        ("desde el 5 de enero", None),
        ("antes del 5 de enero", None),
        ("a partir del 5 de enero", None),
        ("10 al 15", (date(2027, 1, 10), date(2027, 1, 15))),
        ("del 1 de enero de 0001 al 31 de diciembre de 9999", None),
        ("del 1 al 3 de marzo de 2101", None),
    ],
)
def test_a_day_or_a_range(text, expected):
    assert read_answers.days(text, TUESDAY, ZONE) == expected
