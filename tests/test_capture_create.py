import logging
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import psycopg
import pytest
from psycopg import Connection

from brain import availability, capture, capture_store, items, lists, views
from brain.db.session import as_user
from brain.parse import Part
from conftest import USER_A, USER_B, connect
from seed import SEEDS

LIMA = ZoneInfo("America/Lima")
AT = datetime(2026, 12, 22, 17, 0, tzinfo=UTC)  # a Tuesday, 12:00 in Lima
PEOPLE = ("Ana", "Beto", "Rosa", "mamá")


@pytest.fixture
def app(fresh_database: str) -> Iterator[Connection]:
    with psycopg.connect(fresh_database) as conn:
        for user_id in (USER_A, USER_B):
            SEEDS["app_user"](conn, user_id)
    with connect(fresh_database, "app") as conn:
        lists.seed_categories(conn, USER_A, AT)
        with as_user(conn, USER_A):
            availability.seed_week_in(conn, USER_A, AT)
        for name in PEOPLE:
            lists.add(conn, USER_A, "person", name)
        lists.add(conn, USER_A, "project", "remodelación")
        yield conn


def send(conn: Connection, message: str, message_id: int = 1) -> capture.Captured | capture.Proposed:
    return capture.capture(conn, USER_A, AT, message, "telegram", message_id)


def stored(conn: Connection, item_id: uuid.UUID) -> dict:
    """What the database holds of the item, without what is at its default."""
    with as_user(conn, USER_A):
        view = views.get_in(conn, USER_A, item_id)
        row = conn.execute(
            "SELECT repeat_every, repeat_unit, repeat_up_to, repeat_from, pace_every, pace_unit, on_ignore,"
            " turn_days, turn_anchor FROM follow_up WHERE user_id = %s AND item_id = %s",
            [USER_A, item_id],
        ).fetchone()
        moment = conn.execute(
            "SELECT moment FROM item_availability WHERE user_id = %s AND item_id = %s", [USER_A, item_id]
        ).fetchone()
    every, unit, up_to, repeat_from, pace_every, pace_unit, on_ignore, turn_days, anchor = row
    item = view.item
    found = {
        "title": item.title,
        "dates": {role: _shown(value) for role, value in item.dates.items()},
        "people": sorted((entry.name, role) for entry, role in view.people),
        "category": view.category and view.category.name,
        "project": view.project and view.project.name,
        "urgent": item.urgent,
        "private": item.is_private,
        "repeat": every and f"{repeat_from} {every}{f'-{up_to}' if up_to else ''} {unit}",
        "pace": pace_every and f"{pace_every} {pace_unit}",
        "on_ignore": on_ignore != "ask" and on_ignore,
        "turn": turn_days and f"{turn_days} {anchor}",
        "moment": moment and moment[0],
    }
    return {key: value for key, value in found.items() if value}


def _shown(value: items.Day | items.At) -> str:
    if isinstance(value, items.At):
        return f"{value.instant.astimezone(LIMA):%m-%d %H:%M}"
    first, last = f"{value.first:%m-%d}", f"{value.last:%m-%d}"
    return first if first == last else f"{first}..{last}"


def count(conn: Connection, table: str) -> int:
    with as_user(conn, USER_A):
        return conn.execute(f"SELECT count(*) FROM {table} WHERE user_id = %s", [USER_A]).fetchone()[0]


ROWS = {
    "P1": (
        "llamar a la clínica a fines de enero para la cita de febrero",
        {
            "title": "llamar a la clínica para la cita de febrero",
            "dates": {"on": "01-25..01-31"},
            "category": "salud",
            "moment": "office",
        },
    ),
    "P7": (
        "ir al seguro con Ana los primeros días de enero",
        {
            "title": "ir al seguro con Ana",
            "dates": {"on": "01-01..01-07"},
            "people": [("Ana", "with")],
            "category": "salud",
        },
    ),
    "P8": (
        "comprar flores para Ana cada 15 días",
        {
            "title": "comprar flores para Ana",
            "dates": {"on": "12-22"},
            "people": [("Ana", "for")],
            "category": "compras",
            "repeat": "date 15 day",
        },
    ),
    "P11": (
        "arreglar el foco, recuérdame a diario cada hora hasta que lo haga",
        {"title": "arreglar el foco", "category": "casa", "pace": "1 hour", "on_ignore": "never"},
    ),
    "P13": (
        "revisar los objetivos del trabajo todos los días",
        {
            "title": "revisar los objetivos del trabajo",
            "dates": {"on": "12-22"},
            "category": "trabajo",
            "repeat": "date 1 day",
            "moment": "work",
        },
    ),
    "P14": (
        "escribir a mamá al menos cada 2 o 3 días",
        {
            "title": "escribir a mamá",
            "dates": {"start": "12-22", "due": "12-23"},
            "people": [("mamá", "for")],
            "category": "familia",
            "repeat": "done 2-3 day",
        },
    ),
    "P15": (
        "esta semana me toca el arenero, la próxima a Ana",
        {"title": "el arenero", "people": [("Ana", "with")], "turn": "7 2026-12-21"},
    ),
    "P16": ("comprar arena lo antes posible", {"title": "comprar arena", "category": "compras", "urgent": True}),
    "P17": (
        "preguntar a Beto cómo quedó el estudio",
        {"title": "preguntar a Beto cómo quedó el estudio", "people": [("Beto", "from")]},
    ),
    "P18": ('pagar "plan 5 de mayo"', {"title": 'pagar "plan 5 de mayo"', "category": "dinero"}),
    "P19": (
        "🔒 cita médica el viernes",
        {"title": "cita médica", "dates": {"on": "12-25"}, "category": "salud", "private": True},
    ),
    "P23": ("ordenar en la mañana", {"title": "ordenar en la mañana"}),
    "P24": ("llamar a Ana a las 8", {"title": "llamar a Ana", "dates": {"on": "12-22 20:00"}}),
}


@pytest.mark.parametrize(("message", "expected"), ROWS.values(), ids=ROWS)
def test_a_message_is_stored(app: Connection, message: str, expected: dict) -> None:
    result = send(app, message)

    assert result.new
    assert stored(app, result.item_id) == expected
    with as_user(app, USER_A):
        assert capture_store.parts_in(app, USER_A, "telegram:1:0") == list(result.parts)


def test_the_message_is_kept_as_received(app: Connection) -> None:
    result = send(app, "  comprar arena, urgente ")

    with as_user(app, USER_A):
        query = "SELECT source_text, source_key, created_at FROM item WHERE id = %s"
        assert app.execute(query, [result.item_id]).fetchone() == ("  comprar arena, urgente ", "telegram:1:0", AT)


def test_parts_say_what_was_understood(app: Connection) -> None:
    result = send(app, "🔒 cita médica el viernes")

    assert sorted((part.kind, part.status) for part in result.parts) == [
        ("category", "applied"),
        ("date", "applied"),
        ("lock", "applied"),
    ]
    assert result.understood
    assert not send(app, "ordenar en la mañana", 2).understood


def test_the_same_update_twice_makes_one_item(app: Connection) -> None:
    first = send(app, "comprar flores para Ana cada 15 días")
    again = send(app, "comprar flores para Ana cada 15 días")

    assert (again.item_id, again.new, again.understood) == (first.item_id, False, True)
    assert again.parts == first.parts
    assert count(app, "item") == 1
    assert count(app, "capture_part") == len(first.parts)


def test_a_key_that_has_only_parts_gives_them_back(app: Connection) -> None:
    with as_user(app, USER_A):
        added = capture_store.add_in(app, USER_A, AT, "telegram:1:0", None, [(Part("day_off", {}), "applied")])

    assert send(app, "hoy no trabajo") == capture.Proposed(tuple(added))
    assert count(app, "item") == 0


def test_two_connections_with_one_message_make_one_item(app: Connection, fresh_database: str) -> None:
    message = "comprar arena lo antes posible"
    results = []

    with connect(fresh_database, "app") as other:
        with as_user(app, USER_A):
            first = capture.capture_in(app, USER_A, AT, message, "telegram", 1)
            thread = threading.Thread(target=lambda: results.append(send(other, message)))
            thread.start()
            thread.join(0.5)
            assert thread.is_alive()  # it waits for the first
        thread.join(10)

    [second] = results
    assert (second.item_id, second.new, second.parts) == (first.item_id, False, first.parts)
    assert count(app, "item") == 1


@pytest.mark.parametrize("broken", ["read", "known_in"])
def test_a_rule_that_raises_leaves_the_whole_line(
    app: Connection,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    broken: str,
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise KeyError("SECRETWORD")

    monkeypatch.setattr(capture.parse if broken == "read" else capture_store, broken, fail)
    caplog.set_level(logging.DEBUG)

    result = send(app, "comprar flores para Ana cada 15 días")

    assert (result.new, result.understood, result.parts) == (True, False, ())
    assert stored(app, result.item_id) == {"title": "comprar flores para Ana cada 15 días"}
    assert str(result.item_id) in caplog.text
    assert "KeyError" in caplog.text
    assert "SECRET" not in caplog.text
    assert "flores" not in caplog.text


def test_a_refused_turn_leaves_its_words(app: Connection) -> None:
    message = "esta semana me toca el arenero, la próxima a Carla"
    # A name of two people is not saved, so the turn has no one to go to.
    for name in ("Carla Paz", "Carla Ruiz"):
        lists.archive(app, USER_A, "person", lists.add(app, USER_A, "person", name, ["Carla"]), AT)

    result = send(app, message)

    assert stored(app, result.item_id) == {"title": message}
    assert [part.kind for part in result.parts] == ["new_person"]
    with as_user(app, USER_A):
        assert [part.kind for part in capture_store.parts_in(app, USER_A, "telegram:1:0")] == ["new_person"]


def test_a_refused_part_is_rolled_back_alone(app: Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object) -> None:
        raise ValueError("no")

    monkeypatch.setattr(capture.follow_up, "set_pace_in", refuse)

    result = send(app, "arreglar el foco, recuérdame a diario cada hora hasta que lo haga")

    found = stored(app, result.item_id)
    assert "pace" not in found
    assert found["on_ignore"] == "never"
    assert "cada hora" in found["title"]
    assert "hasta que lo haga" not in found["title"]


def test_a_new_name_is_offered_and_not_added(app: Connection) -> None:
    result = send(app, "almorzar con Carla el viernes")

    assert {part.kind: part.status for part in result.parts} == {"date": "applied", "new_person": "offered"}
    assert "people" not in stored(app, result.item_id)
    assert count(app, "person") == len(PEOPLE)


def test_a_name_two_people_have_is_offered(app: Connection) -> None:
    lists.add(app, USER_A, "person", "Ana Paz", ["Anita"])
    lists.add(app, USER_A, "person", "Ana Ruiz", ["Anita"])

    result = send(app, "almorzar con Anita")

    [part] = [part for part in result.parts if part.kind == "person"]
    assert (part.status, len(part.value["people"])) == ("offered", 2)
    assert "people" not in stored(app, result.item_id)


def test_a_trip_is_offered_and_not_added(app: Connection) -> None:
    result = send(app, "el 31 viajo, recuérdame 5 días antes que Ana me debe devolver la maleta")

    assert {part.kind: part.status for part in result.parts} == {
        "date": "applied",
        "person": "applied",
        "trip": "offered",
    }
    assert count(app, "trip") == 0
    assert stored(app, result.item_id)["dates"] == {"start": "12-26", "on": "12-31"}


def test_a_message_that_is_too_long_stores_nothing(app: Connection) -> None:
    with pytest.raises(ValueError):
        send(app, "a" * (lists.MAX_TEXT + 1))

    assert (count(app, "item"), count(app, "capture_part")) == (0, 0)


def test_the_result_shows_no_words(app: Connection) -> None:
    result = send(app, "comprar flores para Carla")

    assert "Carla" not in repr(result)


def test_the_day_is_the_one_in_the_users_zone(app: Connection) -> None:
    late = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)  # still the 22nd in Lima

    result = capture.capture(app, USER_A, late, "pagar la luz mañana", "telegram", 1)

    assert stored(app, result.item_id)["dates"] == {"on": f"{date(2026, 12, 23):%m-%d}"}


def linked_people(conn: Connection, message: str, message_id: int = 1) -> list[str]:
    return sorted(
        f"{name} {role}" for name, role in stored(conn, send(conn, message, message_id).item_id).get("people", [])
    )


def offered_names(conn: Connection, message: str) -> list[str]:
    return sorted(part.value["name"] for part in send(conn, message).parts if part.kind == "new_person")


@pytest.mark.parametrize(
    ("message", "people"),
    [
        ("pagarle 900 dólares a Nora antes del viernes", ["Nora counterparty"]),
        ("Raul me debe 70 soles", ["Raul counterparty"]),
        ("Raul todavía me debe 70 soles", ["Raul counterparty"]),
        ("me debe Raul 70 soles", ["Raul counterparty"]),
        ("tengo 2 mil soles de mi padre", ["Papá counterparty"]),
        ("adelanté 200 soles a Nora", ["Nora counterparty"]),
        ("esta semana me toca la basura, la próxima a Pia Soto", ["Pia Soto with"]),
        ("esta semana le estoy dando la comida a Michi, la próxima semana le toca a Pia", ["Pia with"]),
        ("debo 100 soles a Ana, avisar a Nora", ["Ana counterparty"]),
        ("🔒 Nora me debe 70 soles", ["Nora counterparty"]),
    ],
)
def test_a_person_the_item_needs_is_saved(app: Connection, message: str, people: list[str]) -> None:
    assert linked_people(app, message) == people


@pytest.mark.parametrize(
    ("message", "offered"),
    [
        ("Raul dice que me debe 70 soles", ["Raul"]),
        ("pagar 120 soles a Movistar, llamar a Nora", ["Movistar", "Nora"]),
        ("pagar 50 soles de luz, avisar a Nora", ["Nora"]),
        ("enviar 100 dólares a Lima", ["Lima"]),
        ("debo 50 soles a Nora y a Raul", ["Nora", "Raul"]),
        ("ir al banco con Nora", ["Nora"]),
        ("escribir a Nora", ["Nora"]),
        ("me debe devolver la maleta Nora", []),
        ("Nora, 90 dólares", []),
    ],
)
def test_a_person_the_item_can_do_without_is_only_offered(app: Connection, message: str, offered: list[str]) -> None:
    assert offered_names(app, message) == offered
    assert count(app, "person") == len(PEOPLE)


def test_the_saved_person_has_the_turn(app: Connection) -> None:
    result = send(app, "esta semana me toca la basura, la próxima a Pia")

    assert {part.kind: part.status for part in result.parts}["turn"] == "applied"


def test_two_messages_save_one_person(app: Connection) -> None:
    send(app, "Nora me debe 70 soles")

    send(app, "debo 20 soles a Nora", 2)

    assert len(lists.match(app, USER_A, "person", "Nora")) == 1


def test_what_was_done_is_kept_on_the_part(app: Connection) -> None:
    nora = lists.add(app, USER_A, "person", "Nora")
    lists.archive(app, USER_A, "person", nora, AT)

    [restored] = [part for part in send(app, "Nora me debe 70 soles").parts if part.kind == "person"]
    [made] = [part for part in send(app, "Raul me debe 70 soles", 2).parts if part.kind == "person"]

    assert (restored.value["made"], restored.value["restored"]) == (False, True)
    assert (made.value["made"], made.value["restored"]) == (True, False)


def test_a_name_two_archived_people_have_stays_offered(app: Connection) -> None:
    for name in ("Nora Paz", "Nora Ruiz"):
        lists.archive(app, USER_A, "person", lists.add(app, USER_A, "person", name, ["Nora"]), AT)

    result = send(app, "Nora me debe 70 soles")

    assert {part.kind: part.status for part in result.parts}["new_person"] == "offered"


# `app` knows «mamá», added by hand with no other words.
@pytest.mark.parametrize("word", ["madre", "mamá"])
def test_a_relative_is_the_known_person_whatever_word_they_were_saved_with(app: Connection, word: str) -> None:
    result = send(app, f"escribir a mi {word}")

    assert stored(app, result.item_id)["people"] == [("mamá", "for")]


@pytest.mark.parametrize("word", ["madre", "mamá"])
def test_a_second_deposit_of_a_relative_is_offered_on_the_first(app: Connection, word: str) -> None:
    first = send(app, "tengo 2 mil soles de mi madre")
    [amount] = [part for part in first.parts if part.kind == "amount"]
    capture.confirm_part(app, USER_A, amount.id, AT)

    result = send(app, f"guardé 500 soles de mi {word}", 2)

    assert isinstance(result, capture.Proposed)
    assert [(part.kind, part.item_id) for part in result.parts] == [("deposit", first.item_id)]
