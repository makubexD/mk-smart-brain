"""Names, titles and records the first review of the real-use capture found wrong."""

import time
from datetime import timedelta

import pytest
from psycopg import Connection

from brain import capture, items, ledger, lists
from conftest import USER_A
from test_capture_create import AT, app, count, linked_people, offered_names, send, stored  # noqa: F401


def people(conn: Connection, message: str, message_id: int = 1) -> tuple[list[str], list[str]]:
    """(linked, offered) names of a message."""
    result = send(conn, message, message_id)
    linked = [f"{name} {role}" for name, role in stored(conn, result.item_id).get("people", [])]
    offered = [part.value["name"] for part in result.parts if part.kind == "new_person"]
    return linked, sorted(offered)


@pytest.mark.parametrize(
    ("message", "linked", "offered"),
    [
        # No pronoun or adverb is a name.
        ("Todavía me debe 70 soles Nora", [], []),
        ("Ya me deben 70 soles", [], []),
        ("Ella me debe 50 soles", [], []),
        ("Él me debe 50 soles", [], []),
        ("También me debe 70 soles Nora", [], []),
        ("Mi hermana me debe 50 soles", ["Hermana counterparty"], []),
        ("pagarle 200 soles a Dr. Pérez", [], []),
        # Two people in one debt: nobody is saved (D10).
        ("debo 50 soles a Nora y Raul", [], ["Nora"]),
        ("Carla y Nora me deben 70 soles", [], ["Nora"]),
        ("me debe Nora 70 soles y Raul 30 soles", [], ["Nora"]),
        # An errand or a place after the money is not who it goes to.
        ("pagar 50 soles de luz y avisar a Nora", [], ["Nora"]),
        ("debo 50 soles de luz y enviar el paquete a Nora", [], ["Nora"]),
        ("pagar 80 soles de pasaje a Trujillo", [], ["Trujillo"]),
        ("pagar 30 soles del taxi a Miraflores", [], ["Miraflores"]),
        ("pagar 300 soles de pasaje a Ciudad de México", [], ["Ciudad"]),
        # Money set aside to spend on someone is not theirs.
        ("guardar 200 soles para comprarle un regalo a Nora", [], ["Nora"]),
        ("guardé 500 soles para pagarle a Nora", [], ["Nora"]),
        # Money kept for a new person, and a relative before the name.
        ("tengo 2 mil soles de Nora", [], ["Nora"]),
        ("guardé 500 soles de Nora", [], ["Nora"]),
        ("tengo 2 mil soles de mi tía Carla", ["Carla counterparty"], []),
        ("pagarle 50 soles a mi tía Carla", ["Carla counterparty"], []),
    ],
)
def test_who_is_saved(app: Connection, message: str, linked: list[str], offered: list[str]) -> None:
    assert people(app, message) == (linked, offered)


@pytest.mark.parametrize(
    ("message", "linked", "offered"),
    [
        # Saved: the name is right against the money words.
        ("me debe Nora 70 soles", ["Nora counterparty"], []),
        ("debo 50 soles a Nora", ["Nora counterparty"], []),
        ("le debo a Nora 50 soles", ["Nora counterparty"], []),
        ("a Nora le debo 50 soles", ["Nora counterparty"], []),
        ("debo 50 soles a Nora. Comprar pan y Leche", ["Nora counterparty"], []),
        ("guardé 500 soles de mi mamá", ["mamá counterparty"], []),
        ("Nora Ruiz me debe 70 soles", ["Nora Ruiz counterparty"], []),
        ("pagarles a Nora 50 soles", ["Nora counterparty"], []),
        ("enviar plata a Nora, 50 soles", ["Nora counterparty"], []),
        ("enviar dinero a Nora, 50 soles", ["Nora counterparty"], []),
        # Offered: something stands between the money and the name.
        ("debo 50 soles del almuerzo a Nora", [], ["Nora"]),
        ("debo 50 soles desde ayer a Nora", [], ["Nora"]),
        ("pagar 80 soles pasaje a Trujillo", [], ["Trujillo"]),
        ("pagar 40 soles entrada a Pachacamac", [], ["Pachacamac"]),
        ("guardar 200 soles para el regalo de Nora", [], ["Nora"]),
        # Offered: money kept «de» a word says no person («de Navidad», «de la CTS»).
        ("guardé 500 soles de Navidad", [], ["Navidad"]),
        ("guardé 500 soles de CTS", [], ["CTS"]),
        ("tengo 300 soles de Yape", [], ["Yape"]),
        ("guardar 900 soles de Interbank", [], ["Interbank"]),
        ("guardé 500 soles de Nora", [], ["Nora"]),
        # An adverb or connector that opens a sentence is no name, so nothing is saved or offered.
        ("Siempre me debe 50 soles", [], []),
        ("Solo me debe 50 soles", [], []),
        ("Luego me debe 20 soles", [], []),
        ("comprar pan. Entonces me debe 20 soles", [], []),
        ("privado Casi me debe 20 soles", [], []),
        ("- Nunca me debe 20 soles", [], []),
        ("Finalmente me debe 20 soles", [], []),
        # A name that opens a sentence is saved.
        ("Nora me debe 70 soles", ["Nora counterparty"], []),
        ("Clemente me debe 70 soles", ["Clemente counterparty"], []),
        # Money kept says a person only with a relative.
        ("guardé 500 soles de mi CTS", [], ["CTS"]),
        ("guardé 500 soles de mi Yape", [], ["Yape"]),
        ("guardé 500 soles de mi Sueldo", [], ["Sueldo"]),
        ("guardar 300 soles de mi Banco", [], ["Banco"]),
        ("guardé 500 soles de mi hermana Carla", ["Carla counterparty"], []),
        ("tengo 300 soles de mi abuela", ["Abuela counterparty"], []),
        # A listed opener is no name only where it opens: a company may be called one.
        ("pagar 50 soles a Claro", ["Claro counterparty"], []),
        ("pagar 50 soles a Mira", ["Mira counterparty"], []),
        # An opener before a comma is no second person.
        ("Ayer, Nora me debe 70 soles", ["Nora counterparty"], []),
        ("Oye, Nora me debe 70 soles", ["Nora counterparty"], []),
        ("Mañana, Nora me debe 70 soles", ["Nora counterparty"], []),
        # «plata» is money only right after a money verb.
        ("comprar anillo de plata a Nora, debo 50 soles", [], ["Nora"]),
        ("enviar la plata a Nora, 50 soles", ["Nora counterparty"], []),
        # An opener or a date before the name in the same sentence is no second person.
        ("El lunes, Nora me debe 70 soles", ["Nora counterparty"], []),
        ("Pasado mañana, Nora me debe 70 soles", ["Nora counterparty"], []),
        ("comprar pan. Ayer, Nora me debe 70 soles", ["Nora counterparty"], []),
        # Offered: a second person may be called like a month, a day or an opener.
        ("debo 50 soles a Nora y Julio", [], ["Nora"]),
        ("debo 50 soles a Nora, Julio", [], ["Nora"]),
        ("debo 50 soles a Nora y Domingo", [], ["Nora"]),
        ("debo 50 soles a Nora, Abril", [], ["Nora"]),
        ("debo 50 soles a Nora y Claro", [], ["Nora"]),
        ("debo 50 soles a Nora y Dr. Pérez", [], ["Nora"]),
        ("debo 50 soles a Nora y Ella", [], ["Nora"]),
        ("me debe Nora 70 soles y Julio 30 soles", [], ["Nora"]),
        ("Nora me debe 70 soles y Julio 30 soles", [], ["Nora"]),
        ("Julio, Nora me debe 50 soles", [], ["Nora"]),
        # Offered: someone else shares the debt.
        ("Nora, Raul me deben 50 soles", [], ["Raul"]),
        ("me deben Nora 50 soles", [], ["Nora"]),
        ("debo 50 soles a Nora, Raul y Carla", [], ["Nora"]),
        ("debo 50 soles a Nora, a Raul", [], ["Nora", "Raul"]),
    ],
)
def test_only_a_clear_name_is_saved(app: Connection, message: str, linked: list[str], offered: list[str]) -> None:
    assert people(app, message) == (linked, offered)


@pytest.mark.parametrize(
    "note",
    [
        "no molestar mientras duermo",
        "cuando duermo por favor no avisar",
        pytest.param(
            "cuando duermo, por favor no avisar",
            marks=pytest.mark.xfail(reason="a note split by a comma is not read", strict=True),
        ),
        "por favor no molestar cuando estoy durmiendo",
    ],
)
def test_a_politely_said_sleep_note_leaves_the_title(app: Connection, note: str) -> None:
    title = stored(app, send(app, f"regar las plantas cada hora, {note}").item_id)["title"]

    assert title == "regar las plantas"


def test_a_turn_with_a_relative_and_a_name(app: Connection) -> None:
    result = send(app, "esta semana me toca la basura, la próxima a mi hermano Luis")

    found = stored(app, result.item_id)
    assert (found["title"], found["people"], "turn" in found) == ("la basura", [("Luis", "with")], True)


def test_undoing_a_relative_said_another_way_ends_the_turn(app: Connection) -> None:
    result = send(app, "esta semana me toca la basura, la próxima a mi madre")
    [person] = [part for part in result.parts if part.kind == "person"]

    capture.remove_part(app, USER_A, person.id, AT)

    assert not {"turn", "people"} & set(stored(app, result.item_id))


def test_a_payment_and_a_question_use_the_relatives_other_words(app: Connection) -> None:
    first = send(app, "le debo 200 soles a mi mamá")
    [amount] = [part for part in first.parts if part.kind == "amount"]
    capture.confirm_part(app, USER_A, amount.id, AT)

    paid = send(app, "le pagué 200 soles a mi madre", 2)
    asked = send(app, "¿cuánto le guardo a mi madre?", 3)

    assert isinstance(paid, capture.Proposed)
    [payment] = paid.parts
    assert payment.kind == "payment"
    assert str(first.item_id) in str(payment.value)
    assert asked.kind != "no_one"


def test_a_restored_person_with_old_items_is_archived_again(app: Connection) -> None:
    nora = lists.add(app, USER_A, "person", "Nora")
    items.create(app, USER_A, AT - timedelta(days=30), "Saludar", people=[(nora, "with")])
    lists.archive(app, USER_A, "person", nora, AT)
    result = send(app, "Nora me debe 70 soles")
    [person] = [part for part in result.parts if part.kind == "person"]

    capture.remove_part(app, USER_A, person.id, AT)

    assert not lists.match(app, USER_A, "person", "Nora")


def test_money_for_an_archived_person_with_money_kept_is_offered_as_a_deposit(app: Connection) -> None:
    first = send(app, "tengo 2 mil soles de mi mamá")
    [amount] = [part for part in first.parts if part.kind == "amount"]
    capture.confirm_part(app, USER_A, amount.id, AT)
    [mum] = lists.match(app, USER_A, "person", "mamá")
    lists.archive(app, USER_A, "person", mum, AT)

    result = send(app, "guardé 100 soles de mi mamá", 2)

    assert [part.item_id for part in result.parts if part.kind == "deposit"] == [first.item_id]
    assert ledger.balance(app, USER_A, first.item_id).outstanding == 2000


@pytest.mark.parametrize(
    "message",
    [
        "ponerme los audífonos cada día cuando duermo para no molestar a Bruno",
        "revisar el caño cada hora, no molestar a Nora y cerrar la puerta cuando duermo",
        "comprar pan, avísame el lunes que estoy en casa y debo llamar a Ana",
        "comprar pan, recuérdame el lunes que estoy con Nora en el banco",
    ],
)
def test_words_with_something_to_do_stay(app: Connection, message: str) -> None:
    title = stored(app, send(app, message).item_id)["title"]

    for kept in ("para no molestar a Bruno", "cerrar la puerta", "llamar a Ana", "con Nora"):
        assert kept in title or kept not in message


@pytest.mark.parametrize(
    "message",
    [
        "debo 50 soles\nrecuérdame el lunes " + "y " * 2500 + "\n" + "a Nora\n" * 800,
        "debo 50 soles\n" + "a Nora\n" * 1600,
        "debo 50 soles " + "a Nora " * 1400,
        "Nora me debe 50 soles " + "Nora " * 1900,
        "cada hora " + "y " * 4900 + "x duermo no avisar",
    ],
    ids=["many pieces and words", "many lines", "one line", "one name many times", "many leads"],
)
def test_a_long_message_is_read_quickly(app: Connection, message: str) -> None:
    started = time.perf_counter()

    send(app, message[: lists.MAX_TEXT])

    assert time.perf_counter() - started < 5


@pytest.mark.parametrize(
    "message",
    [
        "le debo 50 soles a Nora y al Paco",
        "le debo 50 soles a Nora y a sus hermanos",
        "le debo 50 soles a Nora y a mis tíos",
        "le debo 50 soles a Nora y a nuestra tía",
        "le debo 50 soles a Nora y también a Paco",
        "le debo 50 soles a Nora o a Paco",
        "le debo 50 soles a Nora con Paco",
        "le debo 50 soles a Nora junto a Paco",
        "le debo 50 soles a Nora además de Paco",
        "le debo 50 soles a Nora y a un amigo",
        "le debo 50 soles a Nora y al señor de la tienda",
        "le debo 20 soles a Nora + Paco",
        "le debo 50 soles a Nora y a su hermana",
        "le debo 50 soles a Nora y su mamá",
        "le debo 50 soles a Nora y a la Carla",
        "le debo 50 soles a Nora y a don Paco",
        "le debo 30 soles a Nora junto con Paco",
        "le debo 20 soles a Nora / Paco",
        "le debo 20 soles a Nora/Paco",
        "le debo 20 soles a Nora&Paco",
        "Nora y su Paco me debe 40 soles",
        "le debo 50 soles a Nora y a la señora Carla",
        "le debo 50 soles a Nora y a mamá",
        "le debo 50 soles a Nora y a la tía Carla",
        "le debo 50 soles a Nora y a su esposo",
    ],
)
def test_nobody_is_saved_when_a_second_person_is_joined(app: Connection, message: str) -> None:
    # «mamá» is saved already, so she is linked: that saves no one.
    assert people(app, message)[0] in ([], ["mamá counterparty"])


@pytest.mark.parametrize(
    "message",
    [
        "le debo 50 soles a Nora más tarde",
        "le debo 50 soles a Nora con Yape",
        "le debo 50 soles a Nora con mi tarjeta",
        "le debo 50 soles a Nora y a la vuelta comprar",
        "le debo 50 soles a Nora, más el pasaje",
        "le debo 50 soles a Nora, el Lunes le pago",
        "a Nora le debo 50 soles, el Lunes le pago",
        "Ayer, Nora me debe 70 soles",
    ],
)
def test_a_joiner_that_leads_to_no_person_leaves_the_name_saved(app: Connection, message: str) -> None:
    assert people(app, message)[0] == ["Nora counterparty"]
