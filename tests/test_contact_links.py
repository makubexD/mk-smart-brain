"""The links that open a chat with a linked person, the text filled in (spec-delivery.md section 5, E13)."""

from urllib.parse import unquote

import pytest

from brain import texts
from brain.channel import Link
from brain.contact_links import links


def urls(phone=None, username=None, role="with", title="Foco", private=False, code="51"):
    return [link.url for link in links(role, title, phone, username, code, private)]


def number_of(phone):
    url = urls(phone)[0]
    return url.removeprefix("https://wa.me/").split("?")[0]


@pytest.mark.parametrize(
    "phone, number",
    [
        ("987 654 321", "51987654321"),
        ("(987) 654.321", "51987654321"),
        ("51987654321", "51987654321"),
        ("519876543", "51519876543"),  # nine digits: a local number that starts like the code
        ("+34 600-000-000", "34600000000"),
        ("0034600000000", "34600000000"),
    ],
)
def test_e13_a_phone_becomes_the_full_international_number(phone, number):
    assert number_of(phone) == number


@pytest.mark.parametrize("phone", ["12ab", "123", "1234567890123456", "+1234567", "٩٨٧٦٥٤٣٢١", "", "+"])
def test_what_cannot_be_read_is_no_phone(phone):
    assert urls(phone) == urls()


def test_e13_a_username_opens_telegram():
    (link,) = links("with", "Foco", None, "@ana_perez", "51", False)

    assert link.kind == "telegram"
    assert link.url.startswith("https://t.me/ana_perez?text=")


@pytest.mark.parametrize("username", ["a b", "abcd", "a" * 33, "@", "ana/perez", "añaperez"])
def test_what_is_not_a_username_is_none(username):
    assert urls(username=username) == urls()


def test_e13_a_person_with_both_has_both_and_with_neither_is_asked_which_contact():
    both = links("with", "Foco", "987654321", "ana_perez", "51", False)
    neither = links("with", "Foco", None, None, "51", False)

    assert [link.kind for link in both] == ["whatsapp", "telegram"]
    assert [link.kind for link in neither] == ["whatsapp"]
    assert neither[0].url.startswith("https://wa.me/?text=")
    assert [link.kind for link in links("with", "Foco", "987654321", None, "51", False)] == ["whatsapp"]


def test_e13_a_private_item_has_no_text():
    assert urls("987654321", "ana_perez", private=True) == [
        "https://wa.me/51987654321?text=",
        "https://t.me/ana_perez?text=",
    ]


def test_the_text_is_percent_encoded():
    title = "a#b&c?d\ne"
    (url,) = urls(role="counterparty", title=title)
    text = url.removeprefix("https://wa.me/?text=")

    assert not set("#&?\n ") & set(text)
    assert unquote(text) == f"Hola, te escribo por: {title}"


@pytest.mark.parametrize(
    "role, text",
    [
        ("counterparty", "Hola, te escribo por: Foco"),
        ("from", "Hola, ¿alguna novedad sobre «Foco»?"),
        ("for", "Hola, ¿cómo estás?"),
        ("with", "Hola, sobre «Foco»: ¿cuándo te viene bien?"),
    ],
)
def test_each_person_role_has_its_text(role, text):
    assert unquote(urls(role=role)[0]).endswith(f"?text={text}")


def test_the_texts_are_declared_and_written():
    texts.import_modules()

    assert "brain.contact_links" in texts.MODULES
    assert texts.check(texts.texts.declared, texts.ES) == []


def test_a_link_is_a_channel_link():
    assert links("for", "x", None, None, "51", False) == (
        Link("whatsapp", "https://wa.me/?text=Hola%2C%20%C2%BFc%C3%B3mo%20est%C3%A1s%3F"),
    )
