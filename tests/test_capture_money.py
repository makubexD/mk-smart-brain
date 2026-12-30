import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime

import psycopg
import pytest
from psycopg import Connection

from brain import availability, capture, follow_up, items, ledger, lists, money_actions
from brain.db.session import as_user
from conftest import USER_A, connect
from seed import SEEDS
from test_capture_confirm import confirm, part_of

AT = datetime(2026, 12, 22, 17, 0, tzinfo=UTC)  # a Tuesday, 12:00 in Lima
PAYDAY = items.Day(date(2026, 12, 31), date(2026, 12, 31))


@pytest.fixture
def app(fresh_database: str) -> Iterator[Connection]:
    with psycopg.connect(fresh_database) as conn:
        SEEDS["app_user"](conn, USER_A)
    with connect(fresh_database, "app") as conn:
        lists.seed_categories(conn, USER_A, AT)
        with as_user(conn, USER_A):
            availability.seed_week_in(conn, USER_A, AT)
        for name in ("Ana", "Beto", "Rosa", "mamá"):
            lists.add(conn, USER_A, "person", name)
        lists.add(conn, USER_A, "project", "remodelación")
        yield conn


def send(conn: Connection, message: str, message_id: int = 1) -> capture.Captured | capture.Proposed:
    return capture.capture(conn, USER_A, AT, message, "telegram", message_id)


def pay_item(conn: Connection, title: str = "Cobrar sueldo") -> uuid.UUID:
    item_id = items.create(conn, USER_A, AT, title, dates={"on": PAYDAY}).item_id
    follow_up.set_repeat(conn, USER_A, item_id, AT, 1, "month")
    return item_id


def rows(conn: Connection, query: str, *values: object) -> list[tuple]:
    with as_user(conn, USER_A):
        return conn.execute(query, values).fetchall()


def record(conn: Connection, item_id: uuid.UUID) -> tuple | None:
    found = rows(conn, "SELECT direction, currency FROM money WHERE item_id = %s", item_id)
    return found[0] if found else None


def title(conn: Connection, item_id: uuid.UUID) -> str:
    return rows(conn, "SELECT title FROM item WHERE id = %s", item_id)[0][0]


def statuses(result: capture.Captured | capture.Proposed) -> dict[str, str]:
    return {part.kind: part.status for part in result.parts}


ROWS = {
    "P3": (
        "pagarle 900 dólares a Ana antes del 7 de enero, recuérdame desde el 5",
        ("owe", "USD"),
        "900",
        "pagarle a Ana",
    ),
    "P4": ("cuando me paguen enviar 150 dólares a Rosa", ("owe", "USD"), "150", "enviar a Rosa"),
    "P6": ("tengo 2 mil soles de mamá guardados", ("held", "PEN"), "2000", "tengo de mamá guardados"),
    "P10": (
        "adelanté 4 mil soles a Beto de la remodelación",
        ("advance", "PEN"),
        "4000",
        "adelanté a Beto de la remodelación",
    ),
    "P12": ("Rosa me debe 80 soles, a más tardar fin de mes", ("owed", "PEN"), "80", "Rosa me debe"),
}


@pytest.mark.parametrize(("message", "money", "amount", "left"), ROWS.values(), ids=ROWS)
def test_money_is_recorded_and_the_amount_only_offered(
    app: Connection, message: str, money: tuple, amount: str, left: str
) -> None:
    pay_item(app)

    result = send(app, message)

    assert record(app, result.item_id) == money
    assert title(app, result.item_id) == left
    [offered] = [part for part in result.parts if part.kind == "amount"]
    assert (offered.status, offered.value) == ("offered", {"amount": amount, "currency": money[1]})
    assert statuses(result)["money"] == "applied"
    assert rows(app, "SELECT 1 FROM ledger_entry") == []


def test_the_item_waits_for_the_pay_item(app: Connection) -> None:
    pay = pay_item(app)

    result = send(app, "cuando me paguen enviar 150 dólares a Rosa")

    assert rows(app, "SELECT waits_for_item_id FROM follow_up WHERE item_id = %s", result.item_id) == [(pay,)]
    [wait] = [part for part in result.parts if part.kind == "wait"]
    assert (wait.status, wait.value) == ("applied", {"for": "pay", "item_id": str(pay)})


@pytest.mark.parametrize("titles", [(), ("Cobrar sueldo", "Cobrar otro sueldo")], ids=["none", "two"])
def test_without_one_pay_item_it_is_offered(app: Connection, titles: tuple) -> None:
    for each in titles:
        pay_item(app, each)

    result = send(app, "cuando me paguen enviar 150 dólares a Rosa")

    assert statuses(result)["pay_item"] == "offered"
    assert "wait" not in statuses(result)
    assert title(app, result.item_id) == "enviar a Rosa"
    assert rows(app, "SELECT waits_for_item_id FROM follow_up WHERE item_id = %s", result.item_id) == [(None,)]


def test_a_repeating_item_has_the_record_and_no_amount(app: Connection) -> None:
    result = send(app, "debo 120 soles de internet cada mes")

    assert record(app, result.item_id) == ("owe", "PEN")
    assert "amount" not in statuses(result)
    assert title(app, result.item_id) == "debo 120 soles de internet"


def test_a_refused_record_offers_no_amount(app: Connection) -> None:
    message = "debo 500 soles a Ana y a Beto"

    result = send(app, message)

    assert record(app, result.item_id) is None
    assert not {"money", "amount"} & set(statuses(result))
    assert title(app, result.item_id) == message


def test_no_money_verb_offers_the_direction(app: Connection) -> None:
    result = send(app, "80 soles de luz")

    assert statuses(result) | {"category": None} == {"direction": "offered", "amount": "offered", "category": None}
    assert record(app, result.item_id) is None


def test_money_for_someone_with_an_open_held_item_is_a_deposit(app: Connection) -> None:
    first = send(app, "guardé 500 soles de mamá")

    second = send(app, "guardé 500 soles de mamá", 2)

    assert isinstance(second, capture.Proposed)
    [deposit] = second.parts
    assert (deposit.kind, deposit.status, deposit.item_id) == ("deposit", "offered", first.item_id)
    assert deposit.value == {"amount": "500", "currency": "PEN", "direction": "held"}
    assert len(rows(app, "SELECT 1 FROM item")) == 1
    assert rows(app, "SELECT 1 FROM ledger_entry") == []
    assert send(app, "guardé 500 soles de mamá", 2) == second


def test_money_with_no_currency_said_is_a_deposit_on_the_open_item(app: Connection) -> None:
    first = send(app, "tengo 2 mil soles de mamá guardados")

    for message_id in (2, 3):
        [deposit] = send(app, "guardé 500 de mamá", message_id).parts
        assert (deposit.kind, deposit.item_id) == ("deposit", first.item_id)


def test_another_currency_held_is_a_new_item(app: Connection) -> None:
    send(app, "guardé 500 soles de mamá")

    second = send(app, "guardé 500 dólares de mamá", 2)

    assert record(app, second.item_id) == ("held", "USD")


def test_a_dropped_held_item_takes_no_deposit(app: Connection) -> None:
    first = send(app, "guardé 500 soles de mamá")
    ledger.drop(app, USER_A, first.item_id, "k1", AT)

    second = send(app, "guardé 500 soles de mamá", 2)

    assert second.item_id != first.item_id


def test_two_connections_with_one_deposit_make_one_proposal(app: Connection, fresh_database: str) -> None:
    send(app, "guardé 500 soles de mamá")
    message = "guardé 200 soles de mamá"
    results = []

    with connect(fresh_database, "app") as other:
        with as_user(app, USER_A):
            first = capture.capture_in(app, USER_A, AT, message, "telegram", 2)
            thread = threading.Thread(target=lambda: results.append(send(other, message, 2)))
            thread.start()
            thread.join(0.5)
            assert thread.is_alive()  # it waits for the first
        thread.join(10)

    assert results == [first]
    assert len(rows(app, "SELECT 1 FROM capture_part WHERE kind = 'deposit'")) == 1


@pytest.mark.parametrize(
    ("message", "direction", "currency", "name"),
    [
        ("le pagué 200 a Ana", "owe", "PEN", "Ana"),
        ("le pagué 200 dólares a Ana", "owe", "USD", "Ana"),
        ("me pagó 200 Rosa", "owed", "PEN", "Rosa"),
        ("Rosa me pagó 200 dólares", "owed", "USD", "Rosa"),
    ],
)
def test_a_payment_of_no_debt_is_an_item_with_that_one_money_offer(
    app: Connection, message: str, direction: str, currency: str, name: str
) -> None:
    result = send(app, message)

    assert title(app, result.item_id) == message
    assert not {"money", "amount", "direction"} & set(statuses(result))
    [offered] = [part for part in result.parts if part.kind == "payment_new"]
    assert (offered.status, offered.item_id) == ("offered", result.item_id)
    assert offered.value == {"amount": "200", "direction": direction, "currency": currency, "name": name}
    assert record(app, result.item_id) is None


def test_money_given_back_offers_nothing(app: Connection) -> None:
    result = send(app, "le devolví 200 a Ana")

    assert "payment_new" not in statuses(result)


def test_a_deposit_ignores_the_words_of_an_amount_the_title_keeps(app: Connection) -> None:
    first = send(app, "guardé 500 soles de mamá")

    second = send(app, "guardé 500 soles de mi mamá", 2)

    assert isinstance(second, capture.Proposed)
    [deposit] = second.parts
    assert (deposit.kind, deposit.item_id) == ("deposit", first.item_id)
    assert len(rows(app, "SELECT 1 FROM item")) == 1


def test_money_kept_for_a_relative_is_shown_by_its_title(app: Connection) -> None:
    result = send(app, "tengo 2 mil soles de mi tía que debo guardar")

    assert confirm(app, part_of(result, "amount")) == "confirmed"

    with as_user(app, USER_A):
        [kept] = money_actions.held_in(app, USER_A)
    assert (kept.name, kept.outstanding) == ("Tía", 2000)
    assert len(rows(app, "SELECT 1 FROM item_person")) == 1


def test_a_relative_saved_takes_the_second_deposit_on_the_first(app: Connection) -> None:
    send(app, "guardé 500 de mi padre")

    second = send(app, "guardé 500 de mi padre", 2)

    assert isinstance(second, capture.Proposed)
    assert statuses(second) == {"deposit": "offered"}
    assert len(rows(app, "SELECT 1 FROM item")) == 1


def test_a_relatives_money_is_no_deposit_on_someone_elses(app: Connection) -> None:
    send(app, "guardé 500 soles de mamá")

    second = send(app, "tengo 300 soles de mi tía, avisar a mamá", 2)

    assert isinstance(second, capture.Captured)
    assert {"money", "amount"} <= set(statuses(second))
    assert not {"deposit", "person"} & set(statuses(second))


def test_removing_an_amount_the_title_kept_leaves_the_title(app: Connection) -> None:
    result = send(app, "devolver los 900 dólares que le debo a Ana")

    capture.remove_part(app, USER_A, part_of(result, "amount"), AT)

    assert title(app, result.item_id) == "devolver los 900 dólares que le debo a Ana"
