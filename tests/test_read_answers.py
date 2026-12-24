from datetime import date, datetime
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
