"""Messages the first real use read wrong, with invented data (docs/plan-r1-capture-fixes-3.md)."""

import tomllib
from datetime import date

import pytest

from brain import lists, read_answers
from brain.parse import Known, read, title
from test_parse import KNOWN, LIMA, NOW, reading, shown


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


@pytest.mark.parametrize(
    ("message", "repeat", "left"),
    [
        ("llamar a Rosa al menos cada 2 días o 3", "repeat done 2-3 day", "llamar a Rosa"),
        ("regar cada 2 días o 3, sin falta", "repeat done 2-3 day", "regar, sin falta"),
        ("regar cada 2 días o 3 veces", "repeat date 2 day", "regar o 3 veces"),
        ("regar cada 3 días o 2", None, None),
        # A known limit: the second number is read only at the end or before punctuation.
        ("tomar cada 2 días o 3 a las 8 pm", "repeat date 2 day", "tomar o 3"),
    ],
)
def test_a_second_number_after_the_unit_is_the_slack(message: str, repeat: str | None, left: str | None) -> None:
    result = reading(message)

    repeats = [shown(part) for part in result.parts if part.kind == "repeat"]
    assert repeats == ([repeat] if repeat else [])
    assert result.title == (left or message)


@pytest.mark.parametrize(
    "message",
    [
        "luego de que me paguen enviar 150 dólares a Rosa",
        "después de que me paguen comprar una silla",
        "luego de cobrar comprar una silla",
    ],
)
def test_other_ways_to_say_when_i_get_paid(message: str) -> None:
    assert "wait" in [part.kind for part in reading(message).parts]


def test_a_date_explained_by_the_pay_waits_for_nothing() -> None:
    read_parts = [shown(part) for part in reading("avisar el 5 de enero que es cuando me pagan").parts]

    assert read_parts == ["on 01-05"]


def test_a_turn_said_another_way_keeps_the_whole_title() -> None:
    message = "esta semana le estoy dando la comida al loro, la próxima semana le toca a Ana"

    result = reading(message)

    [turn] = [part for part in result.parts if part.kind == "turn"]
    assert (turn.value["days"], turn.value["anchor"], turn.value["name"]) == (7, "2026-12-21", "Ana")
    assert "ana with" in [shown(part) for part in result.parts]
    assert result.title == message


def test_the_usual_turn_still_takes_its_words() -> None:
    result = reading("esta semana me toca el arenero, la próxima a Ana")

    assert "turn" in [part.kind for part in result.parts]
    assert result.title == "el arenero"


def test_one_phrase_alone_is_no_turn() -> None:
    result = reading("esta semana le estoy dando la comida al loro")

    assert "turn" not in [part.kind for part in result.parts]


@pytest.mark.parametrize(
    ("message", "dates"),
    [
        ("revisar las muestras esta semana", ["on 12-22..12-27"]),
        ("esta semana llamar a Ana el viernes", ["on 12-25"]),
        ("esta semana correr cada lunes", ["on 12-28"]),
        ("esta semana correr cada 2 días", []),
        ("esta semana a las 8 am correr", ["on 12-23T08:00"]),
        ("reunión el 15/03 esta semana", []),
        ("lo que pasó esta semana pasada", []),
        ("esta semana me toca el arenero, la próxima a Ana", []),
        ("esta semana le estoy dando la comida al loro, la próxima semana le toca a Ana", []),
        ("esta semana le estoy dando la comida al loro", ["on 12-22..12-27"]),
        ("esta semana me toca limpiar", ["on 12-22..12-27"]),
    ],
)
def test_this_week_is_today_to_sunday_when_nothing_else_says_when(message: str, dates: list[str]) -> None:
    result = reading(message)

    assert [shown(part) for part in result.parts if part.kind == "date"] == dates


def test_this_week_stays_in_the_title() -> None:
    message = "revisar las muestras esta semana"

    assert reading(message).title == message


def test_this_week_answers_a_date_question() -> None:
    assert read_answers.days("esta semana", NOW, LIMA) == (date(2026, 12, 22), date(2026, 12, 27))


@pytest.mark.parametrize(
    ("message", "money", "people"),
    [
        ("tengo 2 mil soles de mi tía que debo guardar", ["money held PEN", "amount 2000 PEN"], ["Tía"]),
        ("guardé 500 de mi padre", ["money held PEN", "amount 500 PEN"], ["Papá"]),
        ("tengo 200 soles de mi cuenta", ["direction PEN", "amount 200 PEN"], []),
    ],
)
def test_money_kept_for_a_relative(message: str, money: list[str], people: list[str]) -> None:
    read_parts = [shown(part) for part in reading(message).parts]

    assert [part for part in read_parts if part.split()[0] in ("money", "amount", "direction")] == money
    assert [part.value["name"] for part in reading(message).parts if part.kind == "new_person"] == people


@pytest.mark.parametrize(
    ("message", "trip", "people"),
    [
        ("el 31 viajo a Chile", True, []),
        ("viajo para Chile el 31", True, []),
        ("viajo con Carla", False, ["Carla"]),
        ("viajo a Cusco, escribir a Carla", False, ["Carla"]),
    ],
)
def test_a_place_after_a_trip_word_is_no_person(message: str, trip: bool, people: list[str]) -> None:
    parts = reading(message).parts

    assert ("trip" in [part.kind for part in parts]) == trip
    assert [part.value["name"] for part in parts if part.kind == "new_person"] == people


@pytest.mark.parametrize(
    ("message", "category", "moment"),
    [
        ("debo buscar una mochila", None, None),
        ("ver el análisis de factibilidad", None, None),
        ("sacar el análisis de sangre", "salud", None),
        ("pendientes de mi empresa: facturas, en las noches", "trabajo", "free"),
        ("escribir a mi madre", "familia", None),
    ],
)
def test_the_starting_categories(message: str, category: str | None, moment: str | None) -> None:
    listed = tomllib.loads(lists.CATEGORIES.read_text(encoding="utf-8"))["category"]
    categories = [(each["name"], each["words"]) for each in listed]
    known = Known(categories=categories, work_words=dict(categories)["trabajo"])

    parts = read(message, NOW, LIMA, known, lambda instant: False).parts

    assert [part.value["category"] for part in parts if part.kind == "category"] == ([category] if category else [])
    assert [part.value["moment"] for part in parts if part.kind == "moment"] == ([moment] if moment else [])


@pytest.mark.parametrize(
    "message",
    [
        "esta semana no puedo, llamar a Ana la próxima semana",
        "llamar a Ana la próxima semana, esta semana no",
        "la semana que viene, no esta semana, ver el foco",
        "esta semana que viene llamar a Ana",
        "esta semana santa viajar a Cusco",
    ],
)
def test_another_week_or_not_this_one_gives_no_date(message: str) -> None:
    assert "date" not in [part.kind for part in reading(message).parts]


@pytest.mark.parametrize(
    "message",
    ["viajo el 31 a Chile", "viajo mañana a Chile", "viajo el 5 de enero a Chile", "voy a Chile el 5 de enero"],
)
def test_a_place_after_the_day_is_no_person(message: str) -> None:
    assert "new_person" not in [part.kind for part in reading(message).parts]


@pytest.mark.parametrize(
    ("message", "left"),
    [
        ("el viernes que es feriado a las 8 am correr", None),
        ("pagar el viernes a las 8 am que es urgente", None),
        ("debo 100 soles que vence el viernes", None),
        ("pagarle a Ana 100 soles desde el 5 de enero", "pagarle a Ana"),
    ],
)
def test_no_word_is_left_hanging(message: str, left: str | None) -> None:
    assert reading(message).title == (left or message)


def test_collecting_from_someone_is_not_getting_paid() -> None:
    assert "wait" not in [part.kind for part in reading("luego de cobrar a Ana ir al banco").parts]


def test_no_turn_with_a_word_that_is_no_name() -> None:
    result = reading("esta semana le estoy ayudando a Ana, la próxima a ver")

    assert "turn" not in [part.kind for part in result.parts]


def test_only_one_slack_form_is_read() -> None:
    result = reading("regar cada 2 o 3 días o 4")

    assert [shown(part) for part in result.parts if part.kind == "repeat"] == ["repeat done 2-3 day"]
    assert result.title == "regar o 4"


@pytest.mark.parametrize(
    ("message", "people"),
    [
        ("guardé 300 soles de mi tía Rosa", ["rosa"]),
        ("tengo 300 soles de mi tía guardados, avisar a mamá", []),
        ("guardé 500 soles de mi mamá", ["mum"]),
    ],
)
def test_only_the_relative_beside_the_amount_owns_the_money(message: str, people: list[str]) -> None:
    parts = reading(message).parts

    owners = [part.value["people"][0] for part in parts if part.kind == "person"]
    assert owners == people


@pytest.mark.parametrize("time", ["a mediados de enero", "a principios de enero", "a las 5 pm"])
def test_a_time_after_collecting_the_pay_still_waits(time: str) -> None:
    assert "wait" in [part.kind for part in reading(f"luego de cobrar {time} ir al banco").parts]


def test_what_not_to_do_this_week_keeps_its_date() -> None:
    assert "date" in [part.kind for part in reading("esta semana no olvidar pagar la luz").parts]


@pytest.mark.parametrize(
    "message",
    [
        "guardé 300 soles hoy de mi tía, avisar a Ana",
        "guardé 300 soles en efectivo de mi tía, avisar a Ana",
        "guardé los 300 soles que son de mi tía, avisar a Ana",
        "guardé de mi tía los 300 soles, avisar a Ana",
        "guardé para el cumpleaños de mi mamá 300 soles de Ana",
        "guardé 300 soles de Ana para el cumpleaños de mi mamá",
    ],
)
def test_money_with_two_possible_owners_is_nobodys(message: str) -> None:
    people = [part for part in reading(message).parts if part.kind in ("person", "new_person")]

    assert [part.value["role"] for part in people if part.value["role"] == "counterparty"] == []


@pytest.mark.parametrize(
    "message",
    ["luego de cobrar a la señora Ana ir al banco", "después de cobrar a la vecina comprar pan"],
)
def test_collecting_from_la_someone_is_no_pay_wait(message: str) -> None:
    assert "wait" not in [part.kind for part in reading(message).parts]


def test_a_time_with_inicios_still_waits_and_no_ir_keeps_the_date() -> None:
    assert "wait" in [part.kind for part in reading("después de cobrar a inicios de enero ir al banco").parts]
    assert "date" in [part.kind for part in reading("esta semana no ir al gym").parts]


@pytest.mark.parametrize(
    "message",
    [
        "guardé 300 soles de mi tía\nAna debe saberlo",
        "guardé 300 soles de mi  tía, avisar a Ana",
        "guardé 300 soles de Carla para el cumpleaños de mi mamá",
        "guardé 300 soles del vecino para el cumpleaños de mi mamá",
        "guardé 300 soles de mi prima para el cumpleaños de mi mamá",
    ],
)
def test_money_said_to_be_another_persons_is_nobodys(message: str) -> None:
    roles = [part.value["role"] for part in reading(message).parts if part.kind in ("person", "new_person")]

    assert "counterparty" not in roles


def test_the_same_relative_said_twice_is_one_owner() -> None:
    assert "mum counterparty" in [shown(part) for part in reading("guardé 300 soles de mi mamá, son de mi mamá").parts]


@pytest.mark.parametrize(
    "time", ["a la una,", "a las cinco,", "a las once", "a las doce", "a la quincena", "a la medianoche"]
)
def test_a_time_said_in_words_still_waits(time: str) -> None:
    assert "wait" in [part.kind for part in reading(f"después de cobrar {time} ir al banco").parts]


@pytest.mark.parametrize(
    ("message", "left"),
    [
        ("regar, mandar recordatorio todos los días", "regar"),
        ("ordenar la cochera, avisarme en las noches", "ordenar la cochera"),
        (
            "pagar la luz antes del 9 de enero, mandar aviso desde el 6 de enero que es cuando cobro",
            "pagar la luz",
        ),
        ("repasar inglés, ponme un aviso en las noches que pueda", "repasar inglés"),
        ("regar, recuérdamelo el viernes", "regar"),
        ("regar, recordármelo el viernes", "regar"),
        ("regar, avísamelo mañana", "regar"),
        ("regar, recordarme mañana", "regar"),
        ("regar, mandar un recordatorio mañana", "regar"),
        ("regar; enviarme avisos el viernes. ordenar", "regar; ordenar"),
        ("regar\nrecuérdame el viernes", "regar"),
        ("mirar la puerta, avísame a diario cada hora hasta que lo haga", "mirar la puerta"),
        ("llamar a Nora, avísame el viernes a las 8 p.m.", "llamar a Nora"),
        ("regar, avísame mañana y también en las noches", "regar"),
    ],
)
def test_a_request_to_be_reminded_leaves_the_title(message: str, left: str) -> None:
    assert reading(message).title == left


@pytest.mark.parametrize(
    ("message", "left"),
    [
        ("comprar pan, recuérdame el lunes que estoy libre para llamar a Ana", "llamar a Ana"),
        ("comprar pan, recuérdame el lunes que estoy libre y llamar a Ana", "llamar a Ana"),
        ("enviar 90 dólares a Nora, el viernes", "enviar"),
        ("regar, avísame el viernes con la manguera", "con la manguera"),
    ],
)
def test_a_piece_with_something_to_do_stays(message: str, left: str) -> None:
    assert left in reading(message).title


@pytest.mark.parametrize(
    ("message", "left"),
    [
        ("mandar recordatorio a Bruno que revisemos el plano", None),
        ("avisarme de pagar la luz el viernes", "avisarme de pagar la luz"),
        ("mandar aviso todos los días", None),
        ('regar, "avísame el viernes"', None),
    ],
)
def test_a_request_that_is_the_item_itself_stays(message: str, left: str | None) -> None:
    assert reading(message).title == (left or message)


@pytest.mark.parametrize(
    ("message", "removed", "left"),
    [
        ("regar, mandar recordatorio todos los días", "repeat", "regar, mandar recordatorio todos los días"),
        (
            "mirar la puerta, avísame a diario cada hora hasta que lo haga",
            "on_ignore",
            "mirar la puerta, hasta que lo haga",
        ),
    ],
)
def test_removing_a_part_of_a_request_brings_its_words_back(message: str, removed: str, left: str) -> None:
    parts = reading(message).parts

    assert removed in [part.kind for part in parts]
    assert title(message, [part for part in parts if part.kind != removed]) == left


@pytest.mark.parametrize(
    ("message", "left"),
    [
        ("luego de que me paguen también comprar una silla", "comprar una silla"),
        ("después de cobrar además comprar una silla", "comprar una silla"),
        ("comprar también una silla", None),
        ("comprar una silla luego de cobrar también un banco", "comprar una silla también un banco"),
        ("avisar que esta semana me toca la basura, la próxima a Pia", "la basura"),
        ("recordar que esta semana me toca la basura, la próxima a Pia", "la basura"),
        ("recuérdame que esta semana me toca la basura, la próxima a Pia", "la basura"),
        ("revisar el caño cada hora, ojo que cuando duermo no quiero avisos", "revisar el caño"),
        ("comprar pan, revisar el caño cada hora y no avisar cuando duermo", "comprar pan, revisar el caño"),
        ("revisar el caño cada 2 días, a la hora que estoy durmiendo no molestar", "revisar el caño"),
        (
            "revisar el caño, mandar recordatorio cada hora y no mandar notificaciones cuando duermo",
            "revisar el caño",
        ),
        ("revisar el caño cada hora, no avisar cuando duermo y llevar llave", "revisar el caño, y llevar llave"),
        ("comprar tapones porque duermo mal", None),
        ("comprar tapones cada mes porque duermo mal", "comprar tapones porque duermo mal"),
        ("revisar que no avisar cuando duermo sea opción", None),
        ("adelanté a Tito 2 mil soles del arreglo", None),
        ("adelanté a Tito 2 mil soles de la mudanza", None),
        ("pagar 100 soles del 5 de enero", "pagar"),
        ("pagarle 900 dólares a Ana", "pagarle a Ana"),
    ],
)
def test_words_left_hanging_go_with_their_part(message: str, left: str | None) -> None:
    assert reading(message).title == (left or message)


def _people(message: str, known: Known = KNOWN) -> list[str]:
    parts = read(message, NOW, LIMA, known, lambda instant: False).parts
    return [
        shown(part) if part.kind == "person" else f"{part.value['name']} {part.value['role']}"
        for part in parts
        if part.kind in ("person", "new_person")
    ]


@pytest.mark.parametrize(
    ("message", "people"),
    [
        ("tengo 2 mil soles de mi madre", ["mum counterparty"]),
        ("guardé 300 soles de mi papá", ["Papá counterparty"]),
        ("escribir a mi abuela el viernes", ["Abuela for"]),
        ("tengo 2 mil soles de mi tía Carla", ["Carla counterparty"]),
        ("escribir a mi tía Carla", ["Carla for"]),
        ("pagarle 100 soles a mi hermano", ["Hermano counterparty"]),
        ("mi hermana me debe 50 soles", ["Hermana counterparty"]),
        ("tengo 300 soles de mi tía y de Carla", []),
        ("debo 200 soles de la torta de mi hermana", []),
        ("Raul me debe 70 soles del regalo de mi abuela", ["Raul counterparty"]),
        ("cuidar al perro de mi hermano", []),
        ("cuidar al perro de mi tía Carla", []),
        ("ordenar mi cuarto", []),
    ],
)
def test_a_relative_is_a_person(message: str, people: list[str]) -> None:
    assert _people(message) == people


@pytest.mark.parametrize(
    ("message", "names", "people"),
    [
        ("tengo 2 mil soles de mi tía Rosa", [("aunt", ["Tía"]), ("rosa", ["Rosa"])], ["rosa counterparty"]),
        ("escribir a mi madre", [("mum", ["Mamá", "madre"])], ["mum for"]),
        ("escribir a mi tía Rosa", [("aunt", ["Tía"])], ["Rosa for"]),
    ],
)
def test_a_relative_beside_known_names(message: str, names: list, people: list[str]) -> None:
    assert _people(message, Known(people=names)) == people


def test_a_relative_carries_the_other_words_to_save() -> None:
    parts = read("escribir a mi madre", NOW, LIMA, Known(), lambda _: False).parts
    [part] = [part for part in parts if part.kind == "new_person"]

    assert part.value["words"] == ["madre", "mamá"]
