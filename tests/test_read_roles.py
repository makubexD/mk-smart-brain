from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from brain.read_dates import dates

LIMA = ZoneInfo("America/Lima")
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=LIMA)


def read_all(text):
    return dates(text, NOW, LIMA, lambda instant: False)


def read(text):
    return {role: str(day.first) for role, day in read_all(text).items()}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("antes del 7 de enero", {"due": "2027-01-07"}),
        ("antes de fin de año", {"due": "2026-12-31"}),
        ("a más tardar fin de mes", {"due": "2026-12-31"}),
        ("hasta el viernes", {"due": "2026-12-25"}),
        ("vence el 15", {"due": "2027-01-15"}),
        ("desde el 5", {"start": "2027-01-05"}),
        ("a partir del 5", {"start": "2027-01-05"}),
        ("a partir de mañana", {"start": "2026-12-23"}),
        ("para el viernes", {"on": "2026-12-25"}),
        ("el 31 viajo, recuérdame 5 días antes", {"on": "2026-12-31", "start": "2026-12-26"}),
        ("antes del 7 de enero, recuérdame desde el 5", {"due": "2027-01-07", "start": "2027-01-05"}),
        ("3 días antes del 20 de enero", {"on": "2027-01-20", "start": "2027-01-17"}),
        ("una semana antes de fin de año", {"on": "2026-12-31", "start": "2026-12-24"}),
        ("pagar antes del 30, avísame 2 días antes", {"due": "2026-12-30", "start": "2026-12-28"}),
        ("el 15 de marzo o el 2 de enero", {"on": "2027-01-02"}),
        ("antes del 7 y antes del 5", {"due": "2027-01-07"}),
        ("recuérdame 5 días antes", {}),
        ("el 31, recuérdame 2000 días antes", {"on": "2026-12-31"}),
    ],
)
def test_roles(text, expected):
    assert read(text) == expected


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("el 31 viajo, recuérdame 5 días antes", " viajo, "),
        ("enviar antes del 7 de enero, recuérdame desde el 5", "enviar , "),
        ("3 días antes del 20 de enero ir", "  ir"),
        ("comprar arroz para mañana", "comprar arroz "),
        ("recuérdame el viernes llamar", " llamar"),
        ("el 15 de marzo o el 2 de enero", "el 15 de marzo o "),
    ],
)
def test_the_spans_hold_the_role_words(text, left):
    for day in sorted(read_all(text).values(), key=lambda day: day.start, reverse=True):
        text = text[: day.start] + text[day.end :]

    assert text == left


def test_many_dates_are_read_in_time():
    assert read_all("antes del 7 " * 850)
