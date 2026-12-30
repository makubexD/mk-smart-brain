from datetime import date

import pytest

from brain.read_dates import days
from brain.read_links import mask_names, read

PEOPLE = [
    ("ana", ["Ana"]),
    ("beto", ["Beto"]),
    ("rosa", ["Rosa", "Rosa María"]),
    ("mum", ["Carmen", "mamá"]),
    ("julio", ["Julio"]),
    ("abril", ["Abril"]),
    ("other", ["Lucho", "jefe"]),
    ("boss", ["Marta", "jefe"]),
]
PROJECTS = [("flat", "remodelación")]
CATEGORIES = [("salud", ["cita", "médico"]), ("casa", ["remodelación", "foco"]), ("familia", ["mamá"])]


def read_all(text, has_money=False):
    return read(text, PEOPLE, PROJECTS, CATEGORIES, has_money)


def people(text, **given):
    return [(found.kind, found.value) for found in read_all(text, **given) if found.kind.endswith("person")]


def linked(role, *ids):
    return [("person", {"people": ids, "role": role})]


def offered(name, role=None):
    return [("new_person", {"name": name, "role": role})]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Ana me debe devolver la maleta", linked("from", "ana")),
        ("que Beto me diga", linked("from", "beto")),
        ("preguntar a Beto cómo quedó", linked("from", "beto")),
        ("escribir a mamá", linked("for", "mum")),
        ("escribir a mi mama", linked("for", "mum")),
        ("recordarle a Beto los colores", linked("for", "beto")),
        ("flores para Ana", linked("for", "ana")),
        ("ir al seguro con Ana", linked("with", "ana")),
        ("la próxima a Ana", linked("with", "ana")),
        ("llamar a Ana", []),
        ("ver a rosa maría con calma", []),
        ("flores para Rosa María", linked("for", "rosa")),
        ("salir con jefe", linked("with", "other", "boss")),
        ("llamar a Carla", offered("Carla")),
        ("ir con Carla Paz", offered("Carla Paz", "with")),
        ("Carla me debe", offered("Carla")),
        ("llamar a la clínica", []),
        ("llamar a Anabel", offered("Anabel")),
    ],
)
def test_the_role_of_a_person(text, expected):
    assert people(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("pagarle a Ana", linked("counterparty", "ana")),
        ("debo a Carla", offered("Carla", "counterparty")),
        ("pagar las flores para Ana", linked("for", "ana")),
    ],
)
def test_money_makes_the_counterparty(text, expected):
    assert people(text, has_money=True) == expected


def test_a_known_project_and_the_first_category():
    found = {each.kind: each.value for each in read_all("la remodelación y la cita")}

    assert found == {"project": {"project": "flat"}, "category": {"category": "casa"}}


@pytest.mark.parametrize(("text", "category"), [("las citas", "salud"), ("cambiar focos", "casa")])
def test_a_category_word_may_be_plural(text, category):
    [found] = read_all(text)

    assert found.value == {"category": category}


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("🔒 cita médica", " cita médica"),
        ("🔒cita", "cita"),
        ("Privado: pagar", " pagar"),
        ("privado pagar", " pagar"),
    ],
)
def test_a_locked_message(text, left):
    [lock] = [found for found in read_all(text) if found.kind == "lock"]

    assert text[: lock.start] + text[lock.end :] == left


@pytest.mark.parametrize("text", ["es privado", "privados"])
def test_the_lock_only_starts_a_message(text):
    assert "lock" not in [found.kind for found in read_all(text)]


def test_names_stay_in_the_title():
    assert all(found.start == found.end for found in read_all("ir con Ana y con Carla a la remodelación"))


@pytest.mark.parametrize("text", ["llamar a Julio", "escribir a Abril"])
def test_a_known_name_is_no_date(text):
    assert days(mask_names(text, PEOPLE), date(2026, 12, 22)) == []


@pytest.mark.parametrize(
    ("text", "first"),
    [
        ("pagar el 15 de julio", "2027-07-15"),
        ("a fines de julio", "2027-07-25"),
        ("llamar a Julio el 15 de julio", "2027-07-15"),
        ("viajar en julio", "2027-07-01"),
    ],
)
def test_a_month_that_is_also_a_name_is_still_a_date(text, first):
    [day] = days(mask_names(text, PEOPLE), date(2026, 12, 22))

    assert str(day.first) == first


def test_masking_keeps_the_length():
    assert mask_names("llamar a Rosa María hoy", PEOPLE) == "llamar a            hoy"


def new_projects(text, projects=()):
    return [found.value["name"] for found in read(text, [], list(projects), [], False) if found.kind == "new_project"]


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("revisar el proyecto Aurora", "Aurora"),
        ("pintar para la remodelación del baño", "Remodelación del baño"),
        ("comprar losetas, remodelación de la cocina", "Remodelación de la cocina"),
        ("avanzar el proyecto de la casa nueva", "Casa nueva"),
        ("proyecto Casa Nueva: llamar", "Casa Nueva"),
        ("ver la remodelación", "Remodelación"),
        ("remodelación del 5", "Remodelación"),
        ("ver la remodelación del proyecto Aurora", "Aurora"),
        ("la remodelación de mi tía", "Remodelación"),
    ],
)
def test_a_project_that_does_not_exist_is_read(text, name):
    assert new_projects(text) == [name]


@pytest.mark.parametrize(
    "text",
    [
        "enviar el proyecto al cliente",
        "el proyecto está atrasado",
        "el proyecto es urgente",
        "el proyecto tiene que salir",
        "terminar el proyecto",
        "proyecto para Nora",
        "ver proyectos",
    ],
)
def test_words_that_name_no_project(text):
    assert new_projects(text) == []


def test_a_known_project_is_linked_instead():
    found = read("la remodelación del baño", [], PROJECTS, [], False)

    assert [(each.kind, each.value) for each in found] == [("project", {"project": "flat"})]


def test_a_known_project_that_starts_with_the_name_is_not_offered():
    assert new_projects("ver la remodelación", [("bath", "Remodelación del baño")]) == []
