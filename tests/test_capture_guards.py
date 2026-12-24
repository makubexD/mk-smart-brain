"""What a later message or an old button must not lose or overwrite."""

import uuid

import pytest
from psycopg import Connection

from brain import capture, ledger, views
from brain.db.session import as_user
from conftest import USER_A
from test_capture_confirm import confirm, debt, entries, part_of, payment
from test_capture_create import AT, LIMA, app, send, stored  # noqa: F401  `app` is a fixture


def record(conn: Connection, item_id: uuid.UUID) -> tuple | None:
    with as_user(conn, USER_A):
        query = "SELECT direction, currency, agreed_total FROM money WHERE item_id = %s"
        return conn.execute(query, [item_id]).fetchone()


def kinds(result: capture.Captured | capture.Proposed) -> dict[str, str]:
    return {part.kind: part.status for part in result.parts}


def hours(conn: Connection, item_id: uuid.UUID) -> dict[str, int]:
    with as_user(conn, USER_A):
        dates = views.get_in(conn, USER_A, item_id).item.dates
    return {role: each.instant.astimezone(LIMA).hour for role, each in dates.items()}


def remove(conn: Connection, part_id: uuid.UUID) -> str:
    return capture.remove_part(conn, USER_A, part_id, AT).status


@pytest.mark.parametrize(
    "message",
    ["guardé 500 soles de mamá, devolverlos el viernes", "guardar 200 soles para el regalo de mamá"],
)
def test_a_line_that_says_more_than_a_deposit_is_an_item(app: Connection, message: str) -> None:
    first = send(app, "guardé 500 soles de mamá")

    result = send(app, message, 2)

    assert isinstance(result, capture.Captured) and result.new
    assert kinds(result)["deposit"] == "offered"
    assert not {"money", "amount"} & set(kinds(result))
    assert record(app, result.item_id) is None
    assert "soles" in stored(app, result.item_id)["title"]
    [deposit] = [part for part in result.parts if part.kind == "deposit"]
    assert deposit.item_id == first.item_id
    assert send(app, message, 2).parts == result.parts
    assert confirm(app, deposit.id) == "confirmed"
    assert [item_id for item_id, *_ in entries(app)] == [first.item_id]


def test_both_ends_of_a_slack_repeat_are_swapped(app: Connection) -> None:
    result = send(app, "regar cada 2 o 3 días desde el 5 a las 8")
    part_id = part_of(result, "date")
    before = hours(app, result.item_id)

    confirm(app, part_id)

    assert before == {"start": 20, "due": 20}
    assert hours(app, result.item_id) == {"start": 8, "due": 8}
    confirm(app, part_id)
    assert hours(app, result.item_id) == before


def test_a_swapped_slack_repeat_can_still_be_removed(app: Connection) -> None:
    result = send(app, "regar cada 2 o 3 días desde el 5 a las 8")
    confirm(app, part_of(result, "date"))

    assert remove(app, part_of(result, "repeat")) == "removed"

    assert hours(app, result.item_id) == {"start": 8}


def person_part(result: capture.Captured, conn: Connection, name: str) -> uuid.UUID:
    with as_user(conn, USER_A):
        query = "SELECT id FROM person WHERE user_id = %s AND name = %s"
        person_id = str(conn.execute(query, [USER_A, name]).fetchone()[0])
    [part] = [p for p in result.parts if p.kind == "person" and p.value["people"] == [person_id]]
    return part.id


@pytest.mark.parametrize(("name", "turn"), [("Beto", "applied"), ("Ana", "removed")])
def test_only_the_person_of_the_turn_ends_it(app: Connection, name: str, turn: str) -> None:
    result = send(app, "esta semana me toca cocinar con Beto, la próxima a Ana")

    remove(app, person_part(result, app, name))

    with as_user(app, USER_A):
        query = "SELECT status FROM capture_part WHERE kind = 'turn'"
        assert app.execute(query).fetchone()[0] == turn


def test_a_turn_with_a_possessive_ends_with_its_person(app: Connection) -> None:
    result = send(app, "esta semana me toca cocinar, la próxima a mi mamá")

    assert stored(app, result.item_id)["title"] == "cocinar"
    remove(app, person_part(result, app, "mamá"))
    assert "turn" not in stored(app, result.item_id)


def test_a_name_too_long_to_be_one_is_no_one(app: Connection) -> None:
    assert send(app, "cuánto me debe " + "Q" * 201).kind == "no_one"
    assert send(app, "le pagué 5 a " + "Q" * 201, 2).new


def test_a_payment_is_refused_on_a_record_of_another_direction(app: Connection) -> None:
    item_id = debt(app)
    offered_on_owed = payment(app, "200", item_id, direction="owed")
    before = entries(app)

    with pytest.raises(ValueError):
        confirm(app, offered_on_owed)

    assert entries(app) == before


def test_a_deposit_is_refused_once_the_direction_changed(app: Connection) -> None:
    first = send(app, "guardé 500 soles de mamá")
    second = send(app, "guardé 500 soles de mamá", 2)
    ledger.set_money(app, USER_A, first.item_id, AT, "owe", "PEN")

    with pytest.raises(ValueError):
        confirm(app, part_of(second, "deposit"))

    assert entries(app) == []


def test_another_currency_keeps_the_agreed_total(app: Connection) -> None:
    result = send(app, "adelanté 4 mil soles a Beto")
    ledger.set_money(app, USER_A, result.item_id, AT, "advance", "PEN", 5000)

    confirm(app, part_of(result, "amount"), "USD")

    assert record(app, result.item_id) == ("advance", "USD", 5000)


def test_a_record_made_by_hand_is_not_overwritten(app: Connection) -> None:
    result = send(app, "80 soles de luz")
    ledger.set_money(app, USER_A, result.item_id, AT, "owed", "PEN")

    with pytest.raises(ValueError):
        confirm(app, part_of(result, "direction"), "owe")

    assert record(app, result.item_id)[0] == "owed"


def test_a_name_said_many_times_is_one_part(app: Connection) -> None:
    result = send(app, "comprar " + "para Ana " * 100 + "con Carla " * 100)

    assert [part.kind for part in result.parts if part.kind.endswith("person")] == ["person", "new_person"]


def test_a_bad_day_of_return_is_not_quoted(app: Connection) -> None:
    result = send(app, "el 31 viajo")

    with pytest.raises(ValueError) as refused:
        confirm(app, part_of(result, "trip"), "secreto")

    assert "secreto" not in str(refused.value)
    assert refused.value.__suppress_context__
