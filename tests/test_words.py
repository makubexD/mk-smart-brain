import unicodedata

import pytest

from brain import words


@pytest.mark.parametrize(
    ("text", "folded"),
    [
        ("Médico, Análisis y güero", "medico, analisis y guero"),
        ("MAÑANA el Niño", "mañana el niño"),
        ("comprar 🎂 para Ana", "comprar 🎂 para ana"),
        ("İ", "i"),
    ],
)
def test_fold_keeps_the_length(text, folded):
    assert words.fold(text) == folded
    assert len(folded) == len(text)


def test_fold_reads_decomposed_text_as_composed():
    composed = "Mañana el médico"
    decomposed = unicodedata.normalize("NFD", composed)

    assert words.fold(decomposed) == words.fold(composed)
    assert len(words.fold(decomposed)) == len(composed)


@pytest.mark.parametrize(
    "hidden",
    ["«plan 5 de mayo»", '"plan 5 de mayo"', "“plan 5 de mayo”", "https://x.example/5", "www.x.example/5"],
)
def test_mask_blanks_quotes_and_addresses(hidden):
    assert words.mask(f"pagar {hidden} hoy") == f"pagar {' ' * len(hidden)} hoy"


@pytest.mark.parametrize("text", ["pagar «plan 5 de mayo", 'pagar "plan 5 de mayo', "pagar “plan 5 de mayo"])
def test_mask_leaves_an_unclosed_quote(text):
    assert words.mask(text) == text


def test_the_words_file_loads_from_the_package():
    assert words.load()["ranges"]["mid"] == {"words": ["mediados de"], "first": 12, "last": 18}
