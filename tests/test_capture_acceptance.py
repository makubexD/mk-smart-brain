"""The acceptance rows of spec-capture.md, P1 to P38: each with every part it gets, and nothing else."""

from datetime import datetime

import pytest
from psycopg import Connection

from brain import capture, follow_up, items, lists
from brain.db.session import as_user
from conftest import USER_A
from test_capture_create import AT, LIMA, app, count, send, stored  # noqa: F401  `app` is a fixture


@pytest.fixture
def known(app: Connection) -> Connection:
    """The people, project and categories of `app`, and the pay item."""
    pay = items.create(app, USER_A, AT, "Cobrar sueldo").item_id
    follow_up.set_repeat(app, USER_A, pay, AT, 1, "month")
    return app


def names(conn: Connection) -> dict[str, str]:
    """{id: what it is called} of everything a part may point to."""
    found = {str(e.id): e.name for kind in ("person", "project", "category") for e in lists.entries(conn, USER_A, kind)}
    with as_user(conn, USER_A):
        for item_id, title in conn.execute("SELECT id, title FROM item WHERE user_id = %s", [USER_A]):
            found[str(item_id)] = title
    return found


def when(value: dict) -> str:
    if value["at"]:
        return f"{datetime.fromisoformat(value['at']).astimezone(LIMA):%m-%d %H:%M}"
    first, last = value["first"][5:], value["last"][5:]
    return first if first == last else f"{first}..{last}"


def told(conn: Connection, result: capture.Captured | capture.Proposed) -> list[str]:
    """Each part in a few words, sorted; a `?` marks one that waits for a tap."""
    called = names(conn)
    say = {
        "date": lambda v: f"{v['role']} {when(v)}",
        "repeat": lambda v: f"{v['repeat_from']} {v['every']}{f'-{v["up_to"]}' if v['up_to'] else ''} {v['unit']}",
        "pace": lambda v: f"{v['every']} {v['unit']}",
        "on_ignore": lambda v: v["on_ignore"],
        "turn": lambda v: f"{v['days']} from {v['anchor'][5:]}",
        "wait": lambda v: called[v["item_id"]],
        "moment": lambda v: v["moment"],
        "money": lambda v: f"{v['direction']} {v['currency']}",
        "amount": lambda v: f"{v['amount']} {v['currency']}",
        "deposit": lambda v: f"{v['amount']} {v['currency']}",
        "person": lambda v: f"{'+'.join(called[each] for each in v['people'])} {v['role']}",
        "project": lambda v: called[v["project"]],
        "new_project": lambda v: v["name"],
        "category": lambda v: called[v["category"]],
        "trip": lambda v: v["day"][5:],
        "timezone": lambda v: v["zone"],
    }
    lines = []
    for part in result.parts:
        words = say[part.kind](part.value) if part.kind in say else ""
        lines.append(f"{part.kind} {words}".strip() + ("?" if part.status == "offered" else ""))
    return sorted(lines)


ROWS = {
    "P1": (
        "llamar a la clínica a fines de enero para la cita de febrero",
        ["date on 01-25..01-31", "moment office", "category salud"],
    ),
    "P2": (
        "terminar las facturas antes de fin de año, en las noches",
        ["date due 12-31", "moment free", "category dinero"],
    ),
    "P3": (
        "pagarle 900 dólares a Ana antes del 7 de enero, recuérdame desde el 5",
        ["money owe USD", "amount 900 USD?", "date start 01-05", "date due 01-07", "person Ana counterparty"],
    ),
    "P4": (
        "cuando me paguen enviar 150 dólares a Rosa",
        ["wait Cobrar sueldo", "money owe USD", "amount 150 USD?", "person Rosa counterparty"],
    ),
    "P5": (
        "el 31 viajo, recuérdame 5 días antes que Ana me debe devolver la maleta",
        ["date start 12-26", "date on 12-31", "person Ana from", "trip 12-31?"],
    ),
    "P6": (
        "tengo 2 mil soles de mamá guardados",
        ["money held PEN", "amount 2000 PEN?", "person mamá counterparty", "category familia"],
    ),
    "P7": (
        "ir al seguro con Ana los primeros días de enero",
        ["date on 01-01..01-07", "person Ana with", "category salud"],
    ),
    "P8": ("comprar flores para Ana cada 15 días", ["repeat date 15 day", "person Ana for", "category compras"]),
    "P9": (
        "recordarle a Beto que revisemos los colores de la remodelación",
        ["person Beto for", "project remodelación", "category casa"],
    ),
    "P10": (
        "adelanté 4 mil soles a Beto de la remodelación",
        ["money advance PEN", "amount 4000 PEN?", "person Beto counterparty", "project remodelación", "category casa"],
    ),
    "P11": (
        "arreglar el foco, recuérdame a diario cada hora hasta que lo haga",
        ["pace 1 hour", "on_ignore never", "category casa"],
    ),
    "P12": (
        "Rosa me debe 80 soles, a más tardar fin de mes",
        ["money owed PEN", "amount 80 PEN?", "person Rosa counterparty", "date due 12-31"],
    ),
    "P13": (
        "revisar los objetivos del trabajo todos los días",
        ["repeat date 1 day", "moment work", "category trabajo"],
    ),
    "P14": (
        "escribir a mamá al menos cada 2 o 3 días",
        ["repeat done 2-3 day", "person mamá for", "category familia"],
    ),
    "P15": ("esta semana me toca el arenero, la próxima a Ana", ["turn 7 from 12-21", "person Ana with"]),
    "P16": ("comprar arena lo antes posible", ["urgent", "category compras"]),
    "P17": ("preguntar a Beto cómo quedó el estudio", ["person Beto from"]),
    "P18": ('pagar "plan 5 de mayo"', ["category dinero"]),
    "P19": ("🔒 cita médica el viernes", ["lock", "date on 12-25", "category salud"]),
    "P23": ("ordenar en la mañana", []),
    "P24": ("llamar a Ana a las 8", ["date on 12-22 20:00"]),
    "P26": (
        "luego de que me paguen enviar 150 dólares a Rosa",
        ["wait Cobrar sueldo", "money owe USD", "amount 150 USD?", "person Rosa counterparty"],
    ),
    "P27": (
        "escribir a mamá al menos cada 2 días o 3",
        ["repeat done 2-3 day", "person mamá for", "category familia"],
    ),
    "P28": (
        "esta semana le estoy regando las plantas, la próxima semana le toca a Ana",
        ["turn 7 from 12-21", "person Ana with"],
    ),
    "P29": ("recordarle a Beto las muestras esta semana", ["date on 12-22..12-27", "person Beto for"]),
    "P30": ("tengo 3 mil soles de mi tía guardados", ["money held PEN", "amount 3000 PEN?", "person Tía counterparty"]),
    "P31": ("el 31 viajo a Chile", ["date on 12-31", "trip 12-31?"]),
    "P32": (
        "pagar la luz antes del 9 de enero, mandar aviso desde el 6 de enero que es cuando cobro",
        ["date due 01-09", "date start 01-06", "category dinero"],
    ),
    "P33": ("revisar el caño cada hora, ojo que cuando duermo no quiero avisos", ["pace 1 hour"]),
    "P34": (
        "tengo 2 mil soles de mi madre",
        ["money held PEN", "amount 2000 PEN?", "person mamá counterparty", "category familia"],
    ),
    "P35": (
        "esta semana me toca bañar a Toby, la próxima a Pia",
        ["turn 7 from 12-21", "person Pia with", "new_person?"],
    ),
    "P36": ("el 24 viajo, recuérdame 5 días antes", ["date on 12-24", "date start 12-19", "trip 12-24?"]),
    "P37": ("cotizar la ampliación del baño", ["new_project Ampliación del baño?"]),
    "P38": ("cotizar la remodelación del baño", ["project remodelación", "category casa"]),
}

# The rows whose words about reminding leave the title.
TITLES = {"P32": "pagar la luz", "P33": "revisar el caño", "P36": "viajo"}


@pytest.mark.parametrize(("message", "expected"), ROWS.values(), ids=ROWS)
def test_a_message_gets_these_parts(known: Connection, message: str, expected: list[str]) -> None:
    result = send(known, message)

    assert isinstance(result, capture.Captured) and result.new
    assert told(known, result) == sorted(expected)


@pytest.mark.parametrize("row", TITLES)
def test_the_reminding_words_leave_the_title(known: Connection, row: str) -> None:
    result = send(known, ROWS[row][0])

    assert stored(known, result.item_id)["title"] == TITLES[row]


def test_p34_a_second_deposit_of_a_relative_is_offered_on_the_first(known: Connection) -> None:
    first = send(known, ROWS["P34"][0])
    [amount] = [part for part in first.parts if part.kind == "amount"]
    capture.confirm_part(known, USER_A, amount.id, AT)

    result = send(known, "guardé 500 soles de mi madre", 2)

    assert isinstance(result, capture.Proposed)
    assert told(known, result) == ["deposit 500 PEN?"]
    assert [part.item_id for part in result.parts] == [first.item_id]


def test_p36_the_past_reminder_day_is_marked(known: Connection) -> None:
    result = send(known, ROWS["P36"][0])

    [start] = [part for part in result.parts if part.kind == "date" and part.value["role"] == "start"]
    assert start.value["past"]


def test_p20_the_same_update_twice_is_one_item(known: Connection) -> None:
    before = count(known, "item")

    first, second = send(known, "comprar pan"), send(known, "comprar pan")

    assert (second.item_id, second.new) == (first.item_id, False)
    assert count(known, "item") == before + 1


def test_p21_a_second_deposit_is_offered_on_the_first(known: Connection) -> None:
    first = send(known, "guardé 500 soles de mamá")
    [amount] = [part for part in first.parts if part.kind == "amount"]
    capture.confirm_part(known, USER_A, amount.id, AT)
    before = count(known, "item")

    result = send(known, "guardé 500 soles de mamá", 2)

    assert isinstance(result, capture.Proposed)
    assert told(known, result) == ["deposit 500 PEN?"]
    assert [part.item_id for part in result.parts] == [first.item_id]
    assert count(known, "item") == before


def test_p22_a_rule_that_raises_keeps_the_line(known: Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*arguments: object) -> None:
        raise RuntimeError

    monkeypatch.setattr(capture.parse, "read", broken)

    result = send(known, "llamar a Ana mañana")

    assert (result.parts, result.understood) == ((), False)
    assert stored(known, result.item_id) == {"title": "llamar a Ana mañana"}


def test_p25_a_city_proposes_its_zone(known: Connection) -> None:
    before = count(known, "item")

    result = send(known, "estoy en Madrid")

    assert told(known, result) == ["timezone Europe/Madrid?"]
    assert count(known, "item") == before
    with as_user(known, USER_A):
        query = "SELECT timezone FROM app_user WHERE id = %s"
        assert known.execute(query, [USER_A]).fetchone() == ("America/Lima",)
