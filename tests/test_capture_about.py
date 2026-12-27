import uuid
from datetime import date, time
from decimal import Decimal

import pytest
from psycopg import Connection

from brain import capture, follow_up, items, ledger, lists, read_about
from conftest import USER_A
from test_capture_confirm import confirm, debt, entries, part_of
from test_capture_create import AT, app, count, send, stored  # noqa: F401  `app` is a fixture


def person(conn: Connection, name: str) -> uuid.UUID:
    [person_id] = lists.match(conn, USER_A, "person", name)
    return person_id


def money(conn: Connection, name: str, direction: str, amount: int, currency: str = "PEN") -> uuid.UUID:
    people = [(person(conn, name), "counterparty")]
    item_id = items.create(conn, USER_A, AT, f"{direction} {name}", people=people).item_id
    ledger.set_money(conn, USER_A, item_id, AT, direction, currency)
    ledger.record(conn, USER_A, item_id, AT, "principal", amount, str(uuid.uuid4()))
    return item_id


def offered(result: capture.Proposed) -> list[tuple[uuid.UUID, str]]:
    [part] = result.parts
    assert (part.kind, part.status, part.item_id) == ("payment", "offered", None)
    return [(uuid.UUID(each["item_id"]), each["currency"]) for each in part.value["items"]]


@pytest.mark.parametrize(
    ("message", "name", "direction"),
    [
        ("¿cuánto le guardo a mamá?", "mamá", "held"),
        ("¿Cuánto me debe Rosa?", "Rosa", "owed"),
        ("cuánto me debe mi mamá", "mamá", "owed"),
    ],
)
def test_a_question_about_a_person_is_answered(app: Connection, message: str, name: str, direction: str) -> None:
    money(app, name, direction, 300)
    before = count(app, "item")

    result = send(app, message)

    assert result == capture.Answer("balance", person(app, name), (capture.Row("PEN", Decimal("300")),))
    assert (count(app, "item"), count(app, "capture_part")) == (before, 0)


def test_what_the_user_owes_is_added_up(app: Connection) -> None:
    debt(app, 500)
    debt(app, 100, title="debo más")
    money(app, "Rosa", "owed", 80)

    result = send(app, "¿cuánto debo?")

    assert result == capture.Answer("totals", None, (capture.Row("PEN", Decimal("600")),))


def test_an_item_with_no_amount_is_listed(app: Connection) -> None:
    item_id = send(app, "pagarle 900 dólares a Ana").item_id

    result = send(app, "¿cuánto debo?", 2)

    assert result.rows == (capture.Row("USD", item_id=item_id),)


def test_a_person_with_nothing_open_has_no_rows(app: Connection) -> None:
    assert send(app, "¿cuánto me debe Rosa?") == capture.Answer("balance", person(app, "Rosa"))


def test_two_people_of_the_name_are_asked_about(app: Connection) -> None:
    other = lists.add(app, USER_A, "person", "Rosa Díaz", ["Rosa"])

    result = send(app, "¿cuánto me debe Rosa?")

    assert (result.kind, result.person_id) == ("which_one", None)
    [rosa] = [entry.id for entry in lists.entries(app, USER_A, "person") if entry.name == "Rosa"]
    assert sorted(row.person_id for row in result.rows) == sorted([rosa, other])


def test_an_unknown_name_is_no_one(app: Connection) -> None:
    assert send(app, "¿cuánto me debe Carla?") == capture.Answer("no_one")
    assert count(app, "item") == 0


def test_a_payment_is_offered_on_the_open_item(app: Connection) -> None:
    owed = debt(app)

    result = send(app, "le pagué 200 a Ana")

    assert offered(result) == [(owed, "PEN")]
    assert len(entries(app)) == 1
    assert confirm(app, part_of(result, "payment")) == "confirmed"
    assert (owed, "repayment", Decimal("200"), "PEN") in entries(app)


def test_two_open_items_are_one_offer(app: Connection) -> None:
    first, second = debt(app), debt(app, title="debo otra vez")

    assert sorted(offered(send(app, "le pagué 200 a Ana"))) == sorted([(first, "PEN"), (second, "PEN")])


@pytest.mark.parametrize("message", ["le pagué 200 a Ana", "le pagué 200 a Carla"])
def test_a_payment_that_matches_nothing_is_an_item(app: Connection, message: str) -> None:
    result = send(app, message)

    assert stored(app, result.item_id)["title"] == message


def test_a_currency_said_is_the_only_one_searched(app: Connection) -> None:
    debt(app, currency="USD")

    assert send(app, "le pagué 200 soles a Ana").item_id


def test_a_debt_in_another_currency_is_found_with_none_said(app: Connection) -> None:
    owed = debt(app, currency="USD")

    result = send(app, "le pagué 200 a Ana")

    assert offered(result) == [(owed, "USD")]
    confirm(app, part_of(result, "payment"))
    assert (owed, "repayment", Decimal("200"), "USD") in entries(app)


def test_a_repeating_bill_records_an_occurrence_payment(app: Connection) -> None:
    day = items.Day(date(2026, 12, 31), date(2026, 12, 31))
    people = [(person(app, "Ana"), "counterparty")]
    bill = items.create(app, USER_A, AT, "internet", dates={"due": day}, people=people).item_id
    follow_up.set_repeat(app, USER_A, bill, AT, 1, "month")
    ledger.set_money(app, USER_A, bill, AT, "owe", "PEN")

    result = send(app, "le pagué 120 a Ana")
    confirm(app, part_of(result, "payment"))

    assert entries(app) == [(bill, "occurrence_payment", Decimal("120"), "PEN")]


@pytest.mark.parametrize(
    ("message", "name", "direction"),
    [
        ("devolví 100 a mamá", "mamá", "held"),
        ("me pagó 50 Rosa", "Rosa", "owed"),
        ("Rosa me pagó 50 soles", "Rosa", "owed"),
        ("Beto me devolvió 30", "Beto", "advance"),
    ],
)
def test_each_way_of_paying(app: Connection, message: str, name: str, direction: str) -> None:
    item_id = money(app, name, direction, 300)

    assert offered(send(app, message)) == [(item_id, "PEN")]


@pytest.mark.parametrize(
    "message",
    ["preguntar a Beto cuánto me debe", "devolví el libro a Ana", "pagarle 900 dólares a Ana", "«le pagué 200 a Ana»"],
)
def test_other_words_are_an_item(app: Connection, message: str) -> None:
    debt(app)

    result = send(app, message)

    assert isinstance(result, capture.Captured) and result.new


def test_the_same_update_gives_the_same_parts(app: Connection) -> None:
    debt(app)

    assert send(app, "le pagué 200 a Ana") == send(app, "le pagué 200 a Ana")


@pytest.mark.parametrize(
    ("message", "starts", "ends"),
    [
        ("ahora trabajo de 9 a 0", time(9), time(0)),
        ("ahora trabajo de 9 a 00", time(9), time(0)),
        ("ahora trabajo de 8 a 5", time(8), time(17)),
    ],
)
def test_hours_that_end_at_midnight_are_as_written(message: str, starts: time, ends: time) -> None:
    assert read_about.read(message) == read_about.Week(starts, ends)


@pytest.mark.parametrize("message", ["ahora trabajo de 0 a 0", "ahora trabajo de 13 a 13"])
def test_an_empty_span_of_hours_is_not_offered(message: str) -> None:
    assert read_about.read(message) is None
