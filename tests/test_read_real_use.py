"""Messages the first real use read wrong, with invented data (docs/plan-r1-capture-fixes-3.md)."""

import pytest

from test_parse import reading, shown


@pytest.mark.parametrize(
    ("message", "parts", "left"),
    [
        ("devolver los 900 dólares que le debo a Ana", ["amount 900 USD"], None),
        ("enviar dinero a Rosa, 150 dólares desde mi cuenta", ["amount 150 USD"], None),
        ("tengo 2 mil soles de mi tía", ["amount 2000 PEN"], None),
        ("pagarle 900 dólares a Ana", ["amount 900 USD"], "pagarle a Ana"),
        ("terminar el resumen para antes del viernes", ["due 12-25"], "terminar el resumen"),
        ("avisar desde el 5 de enero que es cuando cobro", ["start 01-05"], None),
        ("ordenar papeles en las noches que pueda", ["moment free"], None),
        ("ordenar papeles, en las noches", ["moment free"], "ordenar papeles"),
    ],
)
def test_a_title_keeps_the_words_a_sentence_needs(message: str, parts: list[str], left: str | None) -> None:
    result = reading(message)

    read_parts = [shown(part) for part in result.parts]
    assert set(parts) <= set(read_parts)
    assert "wait" not in read_parts
    assert result.title == (left or message)


def test_a_kept_date_is_still_hidden_from_the_name_reader() -> None:
    result = reading("avisar para Enero que es cuando cobro")

    assert [part.kind for part in result.parts] == ["date"]
