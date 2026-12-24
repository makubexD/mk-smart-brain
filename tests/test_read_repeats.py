from datetime import date

import pytest

from brain.read_follow import read

TODAY = date(2026, 12, 22)  # a Tuesday
NEXT_MONDAY = date(2026, 12, 28)


def values(text):
    return {found.kind: found.value for found in read(text, TODAY)}


def repeat(every, unit, repeat_from="date", up_to=None):
    return {"repeat": {"every": every, "unit": unit, "repeat_from": repeat_from, "up_to": up_to}}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("cada 15 días", repeat(15, "day")),
        ("cada dos semanas", repeat(2, "week")),
        ("todos los días", repeat(1, "day")),
        ("a diario", repeat(1, "day")),
        ("cada mes", repeat(1, "month")),
        ("todos los meses", repeat(1, "month")),
        ("cada año", repeat(1, "year")),
        ("cada lunes", repeat(1, "week")),
        ("los lunes", repeat(1, "week")),
        ("todos los sábados", repeat(1, "week")),
        ("cada 2 o 3 días", repeat(2, "day", "done", 3)),
        ("al menos cada 3 días", repeat(3, "day", "done")),
        ("al menos cada 2 o 3 días", repeat(2, "day", "done", 3)),
        ("cada hora", {"pace": {"every": 1, "unit": "hour"}}),
        ("a diario cada hora", {"pace": {"every": 1, "unit": "hour"}}),
        ("cada 2 horas", {"pace": {"every": 2, "unit": "hour"}}),
        ("insísteme", {"on_ignore": "escalate"}),
        ("hasta que lo haga", {"on_ignore": "never"}),
        ("lo antes posible", {"urgent": True}),
        ("cuanto antes", {"urgent": True}),
        ("URGENTE", {"urgent": True}),
    ],
)
def test_what_is_read(text, expected):
    assert values(text) == expected


@pytest.mark.parametrize(
    "text",
    ["cada 5000 días", "cada 0 días", "cada 3 o 2 días", "cada " + "9" * 5000 + " días", "el diario", "el lunes"],
)
def test_what_is_not_read(text):
    assert values(text) == {}


@pytest.mark.parametrize("text", ["cada lunes", "los lunes"])
def test_a_weekday_repeat_names_its_first_day(text):
    [found] = read(text, TODAY)

    assert found.on == NEXT_MONDAY


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("arreglar el foco, recuérdame a diario cada hora hasta que lo haga", "arreglar el foco,  "),
        ("comprar flores cada 15 días", "comprar flores "),
    ],
)
def test_the_spans_hold_the_words_read(text, left):
    for found in reversed(read(text, TODAY)):
        text = text[: found.start] + text[found.end :]

    assert text == left
