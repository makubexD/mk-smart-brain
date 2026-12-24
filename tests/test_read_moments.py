from datetime import date

import pytest

from brain.read_follow import read

TODAY = date(2026, 12, 22)  # a Tuesday
WORK = ["oficina", "reunión", "informe", "objetivos"]


def values(text):
    return {found.kind: found.value for found in read(text, TODAY, WORK)}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("en mi rato libre", {"moment": "free"}),
        ("en las noches", {"moment": "free"}),
        ("los fines de semana", {"moment": "free"}),
        ("llamar a la clínica", {"moment": "office"}),
        ("llamar al banco", {"moment": "office"}),
        ("revisar los objetivos", {"moment": "work"}),
        ("preparar los informes", {"moment": "work"}),
        ("llamar al banco por el informe", {"moment": "office"}),
        ("revisar el informe en las noches", {"moment": "free"}),
        ("cuando me paguen", {"wait": "pay"}),
        ("después de cobrar", {"wait": "pay"}),
        ("viajo el 31", {"trip": True}),
        ("llamar a Ana", {}),
        ("llamar a la bancada", {}),
        ("esta semana me toca el arenero", {}),
        ("la próxima a Ana", {}),
    ],
)
def test_what_is_read(text, expected):
    assert values(text) == expected


def test_no_work_words_means_no_work_moment():
    assert read("revisar los objetivos", TODAY) == []


def test_a_turn_starts_on_this_monday_and_holds_the_name():
    text = "esta semana me toca el arenero, la próxima a Ana"

    [turn] = read(text, TODAY)

    assert turn.value == {"days": 7, "anchor": date(2026, 12, 21)}
    assert text[slice(*turn.name)] == "Ana"
    assert [text[start:end] for start, end in ((turn.start, turn.end), *turn.also)] == [
        "esta semana me toca",
        "la próxima a Ana",
    ]


@pytest.mark.parametrize("text", ["llamar a la clínica", "revisar los objetivos", "el 31 viajo"])
def test_words_that_only_imply_stay_in_the_title(text):
    [found] = read(text, TODAY, WORK)

    assert found.start == found.end
