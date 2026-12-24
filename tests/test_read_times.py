from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from brain.read_dates import dates

LIMA = ZoneInfo("America/Lima")
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=LIMA)  # a Tuesday


def read(text, now=NOW, asleep=lambda instant: instant.hour < 7):
    return dates(text, now, LIMA, asleep)


def shown(instant):
    return instant and f"{instant:%d %H:%M}"


def instants(text, **given):
    return {role: shown(day.at) for role, day in read(text, **given).items()}


@pytest.mark.parametrize(
    ("text", "at"),
    [
        ("a las 8", "22 20:00"),
        ("a las 2", "22 14:00"),
        ("a las 12", "23 12:00"),
        ("6 pm", "22 18:00"),
        ("6pm", "22 18:00"),
        ("8 de la mañana", "23 08:00"),
        ("a las 8 en la mañana", "23 08:00"),
        ("12 de la noche", "23 00:00"),
        ("1 de la noche", "23 01:00"),
        ("al mediodía", "23 12:00"),
        ("a las 23", "22 23:00"),
        ("a las 3 de la mañana", "23 03:00"),
        ("a las 8:30", "22 20:30"),
        ("a las 8 y media", "22 20:30"),
        ("a las 8 y cuarto", "22 20:15"),
        ("a la 1", "22 13:00"),
        ("a las 8.", "22 20:00"),
    ],
)
def test_a_time_today_or_next(text, at):
    assert instants(text) == {"on": at}


@pytest.mark.parametrize(
    ("text", "at", "left"),
    [
        ("reunión a las 15 horas", "22 15:00", "reunión "),
        ("reunión mañana a las 15 horas", "23 15:00", "reunión  "),
        ("reunión a las 15:30 horas", "22 15:30", "reunión "),
        ("reunión a la 1 hora", "22 13:00", "reunión "),
    ],
)
def test_an_hour_word_is_part_of_the_time(text, at, left):
    found = read(text)
    [day] = found.values()
    spans = {(day.start, day.end), day.time}
    for start, end in sorted(spans, reverse=True):
        text = text[:start] + text[end:]

    assert (shown(day.at), text) == (at, left)


@pytest.mark.parametrize(
    "text",
    [
        "invitar a las 3 hermanas",
        "tomar la pastilla cada 8 horas",
        "trabajé 3 horas de la tarde",
        "a las 25",
        "a las 8:75",
        "a las 8 soles",
        "a las 8 menos cuarto",
        "a las 8 y 10",
        "a las 8 y pico",
        "a las 8 o 9",
        "a las 8-9",
        "a las 8.30",
        "a las 15 am",
        "pagar las 3 facturas",
        "ver 3 en la tarde",
    ],
)
def test_what_is_not_a_time(text):
    assert read(text) == {}


def test_a_time_on_a_given_day():
    assert instants("el viernes a las 9") == {"on": "25 09:00"}
    assert instants("a las 9 el viernes") == {"on": "25 09:00"}


def test_a_time_takes_the_role_of_its_day_or_its_own_words():
    assert instants("antes del viernes a las 9") == {"due": "25 09:00"}
    assert instants("mañana antes de las 5") == {"due": "23 17:00"}
    assert instants("antes de las 6 pm") == {"due": "22 18:00"}
    assert instants("el 31 desde las 8") == {"start": "31 08:00"}


def test_the_user_asleep_takes_the_later_one():
    assert instants("a las 7", asleep=lambda instant: instant.hour < 9) == {"on": "22 19:00"}


def test_the_other_instant_is_the_next_such_time():
    [day] = read("a las 8").values()

    assert shown(day.other) == "23 08:00"


def test_a_said_period_has_no_other_instant():
    [day] = read("a las 8 pm").values()

    assert day.other is None


def test_a_past_time_of_a_given_day_is_left():
    [day] = read("hoy a las 8 de la mañana").values()

    assert day.at is None


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("el viernes a las 9 llamar", "  llamar"),
        ("llamar recuérdame a las 8", "llamar "),
        ("8 de la mañana correr", " correr"),
    ],
)
def test_the_spans_hold_the_time_words(text, left):
    spans = [span for day in read(text).values() for span in ((day.start, day.end), day.time)]
    for start, end in sorted(set(spans), reverse=True):
        text = text[:start] + text[end:]

    assert text == left
