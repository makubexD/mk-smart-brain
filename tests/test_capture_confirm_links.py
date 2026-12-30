import uuid
from collections.abc import Callable
from datetime import date, datetime

import pytest
from psycopg import Connection

from brain import capture, follow_up, items, lists, views
from brain.db.session import as_user
from brain.errors import SeveralPeople
from conftest import USER_A
from test_capture_confirm import at_once, confirm, part_of
from test_capture_create import AT, LIMA, app, send, stored  # noqa: F401  `app` is a fixture


def linked(conn: Connection, item_id: uuid.UUID) -> list[tuple[str, str]]:
    return stored(conn, item_id).get("people", [])


def people_named(conn: Connection, name: str) -> list[uuid.UUID]:
    return lists.match(conn, USER_A, "person", name, archived=True)


def awaited(conn: Connection, item_id: uuid.UUID) -> uuid.UUID | None:
    with as_user(conn, USER_A):
        query = "SELECT waits_for_item_id FROM follow_up WHERE user_id = %s AND item_id = %s"
        return conn.execute(query, [USER_A, item_id]).fetchone()[0]


def items_titled(conn: Connection, title: str) -> int:
    with as_user(conn, USER_A):
        query = "SELECT count(*) FROM item WHERE user_id = %s AND title = %s"
        return conn.execute(query, [USER_A, title]).fetchone()[0]


def at_time(conn: Connection, item_id: uuid.UUID, role: str = "on") -> datetime:
    with as_user(conn, USER_A):
        return views.get_in(conn, USER_A, item_id).item.dates[role].instant.astimezone(LIMA)


def test_the_person_picked_is_linked(app: Connection) -> None:
    other = lists.add(app, USER_A, "person", "Ana María", ["Ana"])
    result = send(app, "comprar un regalo para Ana")
    part_id = part_of(result, "person")

    for choice in (None, uuid.uuid4()):
        with pytest.raises(ValueError):
            confirm(app, part_id, choice)
    assert confirm(app, part_id, other) == "confirmed"

    assert linked(app, result.item_id) == [("Ana María", "for")]


def test_a_new_person_is_added_once(app: Connection) -> None:
    result = send(app, "comprar un regalo para Carla")

    assert confirm(app, part_of(result, "new_person")) == "confirmed"
    assert confirm(app, part_of(result, "new_person")) == "confirmed"

    assert len(people_named(app, "Carla")) == 1
    assert linked(app, result.item_id) == [("Carla", "for")]


def test_an_archived_person_is_restored_and_linked(app: Connection) -> None:
    result = send(app, "comprar un regalo para Carla")
    carla = lists.add(app, USER_A, "person", "Carla")
    lists.archive(app, USER_A, "person", carla, AT)

    confirm(app, part_of(result, "new_person"))

    assert lists.match(app, USER_A, "person", "Carla") == [carla]
    assert linked(app, result.item_id) == [("Carla", "for")]


def test_two_people_of_the_name_are_asked_about(app: Connection) -> None:
    result = send(app, "comprar un regalo para Carla")
    first = lists.add(app, USER_A, "person", "Carla Ruiz", ["Carla"])
    second = lists.add(app, USER_A, "person", "Carla Soto", ["Carla"])

    part_id = part_of(result, "new_person")

    with pytest.raises(SeveralPeople) as asked:
        confirm(app, part_id)

    assert set(asked.value.people) == {first, second}
    assert linked(app, result.item_id) == []
    assert len(people_named(app, "Carla")) == 2
    assert confirm(app, part_id, second) == "confirmed"
    assert linked(app, result.item_id) == [("Carla Soto", "for")]


def test_two_connections_add_one_person(app: Connection, fresh_database: str) -> None:
    first, second = send(app, "comprar un regalo para Carla"), send(app, "llamar para Carla", 2)

    [outcome] = at_once(
        app,
        fresh_database,
        lambda c: capture.confirm_part_in(c, USER_A, part_of(first, "new_person"), AT),
        lambda c: capture.confirm_part(c, USER_A, part_of(second, "new_person"), AT),
    )

    assert outcome.status == "confirmed"
    assert len(people_named(app, "Carla")) == 1


@pytest.mark.parametrize(
    ("day", "expected"),
    [(22, date(2026, 12, 22)), (5, date(2027, 1, 5)), (31, date(2026, 12, 31))],
)
def test_a_day_of_the_month_makes_the_pay_item(app: Connection, day: int, expected: date) -> None:
    result = send(app, "cuando me paguen comprar zapatos")

    assert confirm(app, part_of(result, "pay_item"), day) == "confirmed"
    assert confirm(app, part_of(result, "pay_item"), day) == "confirmed"

    made = stored(app, awaited(app, result.item_id))
    assert (made["title"], made["repeat"]) == ("Cobrar sueldo", "date 1 month")
    assert made["dates"] == {"on": f"{expected:%m-%d}"}
    assert items_titled(app, "Cobrar sueldo") == 1


@pytest.mark.parametrize("choice", [None, 0, 32, True, "no"])
def test_a_pay_item_needs_a_day_or_an_item(app: Connection, choice: object) -> None:
    result = send(app, "cuando me paguen comprar zapatos")

    with pytest.raises(ValueError):
        confirm(app, part_of(result, "pay_item"), choice)

    assert awaited(app, result.item_id) is None


def test_the_item_picked_is_waited_for(app: Connection) -> None:
    result = send(app, "cuando me paguen comprar zapatos")
    other = items.create(app, USER_A, AT, "cobrar la renta").item_id

    assert confirm(app, part_of(result, "pay_item"), str(other)) == "confirmed"

    assert awaited(app, result.item_id) == other


def test_two_messages_make_one_pay_item(app: Connection) -> None:
    first = send(app, "cuando me paguen comprar zapatos")
    second = send(app, "cuando me paguen comprar medias", 2)

    confirm(app, part_of(first, "pay_item"), 30)
    confirm(app, part_of(second, "pay_item"), 30)

    assert awaited(app, first.item_id) == awaited(app, second.item_id)
    assert items_titled(app, "Cobrar sueldo") == 1


@pytest.mark.parametrize("message", ["llamar al banco a las 8", "regar a las 8 todos los días"])
def test_a_second_tap_swaps_the_time_back(app: Connection, message: str) -> None:
    result = send(app, message)
    before = stored(app, result.item_id)
    first = at_time(app, result.item_id)

    assert confirm(app, part_of(result, "date")) == "applied"
    swapped = at_time(app, result.item_id)
    assert swapped != first
    assert swapped.hour % 12 == first.hour % 12
    assert stored(app, result.item_id).get("repeat") == before.get("repeat")

    confirm(app, part_of(result, "date"))
    assert at_time(app, result.item_id) == first


def test_a_date_changed_since_is_left_alone(app: Connection) -> None:
    result = send(app, "llamar al banco a las 8")
    moved = items.Day(date(2026, 12, 30), date(2026, 12, 30))
    items.set_date(app, USER_A, result.item_id, AT, "on", moved)

    confirm(app, part_of(result, "date"))

    assert stored(app, result.item_id)["dates"] == {"on": "12-30"}


def test_a_swap_keeps_how_far_a_repeat_goes(app: Connection) -> None:
    result = send(app, "llamar al banco a las 8")
    follow_up.set_repeat(app, USER_A, result.item_id, AT, 2, "week", "done")

    confirm(app, part_of(result, "date"))

    assert stored(app, result.item_id)["repeat"] == "done 2 week"


@pytest.mark.parametrize("message", ["llamar al banco a las 8", "regar a las 8 todos los días"])
def test_a_swapped_time_can_be_removed(app: Connection, message: str) -> None:
    result = send(app, message)
    confirm(app, part_of(result, "date"))

    removed = capture.remove_part(app, USER_A, part_of(result, "date"), AT)

    assert removed.status == "removed"
    assert "on" not in stored(app, result.item_id).get("dates", {})


def test_a_relative_is_saved_with_the_other_words(app: Connection) -> None:
    result = send(app, "escribir a mi padre")

    assert confirm(app, part_of(result, "new_person")) == "confirmed"

    [father] = [each for each in lists.entries(app, USER_A, "person") if each.name == "Papá"]
    assert father.also_called == ["padre", "papá"]
    assert linked(app, result.item_id) == [("Papá", "for")]


def test_a_payment_to_a_relative_offers_the_saved_name(app: Connection) -> None:
    result = send(app, "le pagué 200 soles a mi padre")

    assert confirm(app, part_of(result, "payment_new")) == "confirmed"

    assert people_named(app, "padre") == people_named(app, "Papá")
    assert len(people_named(app, "Papá")) == 1


@pytest.mark.parametrize("earlier", ["pay", "capture"])
def test_saving_a_person_and_a_pay_day_tap_both_finish(app: Connection, fresh_database: str, earlier: str) -> None:
    waiting = send(app, "cuando me paguen comprar zapatos")
    [part] = [part for part in waiting.parts if part.kind == "pay_item"]
    message = "cuando me paguen pagarle 900 dólares a Nora"

    def tap(conn: Connection) -> object:
        return capture.confirm_part_in(conn, USER_A, part.id, AT, 5)

    def owe(conn: Connection) -> object:
        return capture.capture_in(conn, USER_A, AT, message, "telegram", 2)

    def alone(call: Callable) -> Callable:
        def run(conn: Connection) -> object:
            with as_user(conn, USER_A):
                return call(conn)

        return run

    first, second = (tap, owe) if earlier == "pay" else (owe, tap)

    [outcome] = at_once(app, fresh_database, first, alone(second))

    assert not isinstance(outcome, Exception)
    assert len(lists.match(app, USER_A, "person", "Nora")) == 1
