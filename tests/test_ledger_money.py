"""Setting and removing money from Python (spec-ledger.md sections 2 and 5)."""

from datetime import UTC, datetime
from decimal import Decimal

import psycopg
import pytest

from brain import items, ledger, settings
from brain.db.session import as_user
from brain.errors import HeldOpen, NotFound
from conftest import USER_A, USER_B, connect
from seed import row_id

# SEEDED has the advance and its principal of 100.
SEEDED, PERSON = row_id(USER_A, "item"), row_id(USER_A, "person")
AT = datetime(2026, 1, 10, 17, 0, tzinfo=UTC)


@pytest.fixture
def conn(seeded_database):
    with connect(seeded_database, "app") as conn:
        yield conn


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        yield conn


def add(conn, title="Pagar", **fields):
    return items.create(conn, USER_A, AT, title, **fields).item_id


def record(admin, item_id):
    query = "SELECT direction, currency, agreed_total FROM money WHERE item_id = %s"
    return admin.execute(query, [item_id]).fetchone()


def test_a_record_takes_the_default_currency_and_keeps_its_own(conn, admin):
    first, second = add(conn), add(conn)

    ledger.set_money(conn, USER_A, first, AT, "owe")
    settings.registry.set_value(conn, USER_A, "default_currency", "USD", AT)
    ledger.set_money(conn, USER_A, second, AT, "owe")
    ledger.set_money(conn, USER_A, first, AT, "owed")

    assert record(admin, first) == ("owed", "PEN", None)
    assert record(admin, second) == ("owe", "USD", None)


@pytest.mark.parametrize("value", ["usd", "US", "DOLLAR", ""])
def test_a_default_currency_is_three_capital_letters(conn, value):
    with pytest.raises(ValueError):
        settings.registry.set_value(conn, USER_A, "default_currency", value, AT)


def test_every_field_is_set_and_the_record_is_removed(conn, admin):
    item_id = add(conn)

    ledger.set_money(conn, USER_A, item_id, AT, "advance", "USD", Decimal("80.50"))
    assert record(admin, item_id) == ("advance", "USD", Decimal("80.50"))
    ledger.set_money(conn, USER_A, item_id, AT, "advance", agreed_total=90)
    assert record(admin, item_id) == ("advance", "USD", 90)
    ledger.set_money(conn, USER_A, item_id, AT, "advance")
    assert record(admin, item_id) == ("advance", "USD", None)

    assert ledger.remove_money(conn, USER_A, item_id, AT) is True
    assert ledger.remove_money(conn, USER_A, item_id, AT) is False
    assert record(admin, item_id) is None


@pytest.mark.parametrize(
    "fields",
    [
        {"direction": "lent"},
        {"currency": "pen"},
        {"currency": "PEN\n"},
        {"direction": "owe", "agreed_total": Decimal("7777")},
        {"agreed_total": 7777.0},
        {"agreed_total": True},
        {"agreed_total": "7777"},
        {"agreed_total": Decimal("NaN")},
        {"agreed_total": Decimal("sNaN")},
        {"agreed_total": Decimal("Infinity")},
        {"agreed_total": 0},
        {"agreed_total": -7777},
        {"agreed_total": Decimal("7.777")},
        {"agreed_total": 10**14},
        {"agreed_total": 10**40},
    ],
    ids=str,
)
def test_a_bad_value_writes_nothing(conn, admin, fields):
    item_id = add(conn)

    with pytest.raises(ValueError) as error:
        ledger.set_money(conn, USER_A, item_id, AT, **{"direction": "advance", **fields})

    assert "777" not in repr(error.value)
    assert record(admin, item_id) is None


def test_the_largest_amount_is_accepted(conn, admin):
    item_id = add(conn)

    ledger.set_money(conn, USER_A, item_id, AT, "advance", agreed_total=Decimal("99999999999999.99"))

    assert record(admin, item_id)[2] == Decimal("99999999999999.99")


def test_a_refusal_of_the_database_is_a_value_error(conn, admin):
    with pytest.raises(ValueError):
        ledger.set_money(conn, USER_A, SEEDED, AT, "owe")
    with pytest.raises(ValueError):
        ledger.remove_money(conn, USER_A, SEEDED, AT)

    assert record(admin, SEEDED) == ("advance", "PEN", None)


@pytest.mark.parametrize("call", [ledger.set_money, ledger.remove_money])
def test_another_users_item_is_not_found(conn, call):
    fields = ["owe"] if call is ledger.set_money else []

    with pytest.raises(NotFound):
        call(conn, USER_A, row_id(USER_B, "item"), AT, *fields)


def test_a_second_counterparty_is_refused(conn, admin):
    item_id = add(conn, people=[(PERSON, "counterparty")])
    ledger.set_money(conn, USER_A, item_id, AT, "owe")
    other = row_id(USER_A, "other person")
    admin.execute("INSERT INTO person (id, user_id, name) VALUES (%s, %s, 'Luis')", [other, USER_A])

    with pytest.raises(ValueError):
        items.add_person(conn, USER_A, item_id, AT, other, "counterparty")
    # The same one again changes nothing.
    items.add_person(conn, USER_A, item_id, AT, PERSON, "counterparty")


def test_a_second_open_held_item_names_the_first(conn, admin):
    first, second = add(conn, people=[(PERSON, "counterparty")]), add(conn)
    ledger.set_money(conn, USER_A, first, AT, "held")
    ledger.set_money(conn, USER_A, second, AT, "held")

    with as_user(conn, USER_A):
        with pytest.raises(HeldOpen) as error:
            items.add_person_in(conn, USER_A, second, AT, PERSON, "counterparty")
        # The refusal undid only itself.
        items.add_person_in(conn, USER_A, second, AT, PERSON, "for")

    assert error.value.item_id == first
    query = "SELECT role FROM item_person WHERE item_id = %s"
    assert admin.execute(query, [second]).fetchall() == [("for",)]


def test_an_unknown_person_is_still_not_found(conn):
    with pytest.raises(NotFound):
        items.add_person(conn, USER_A, SEEDED, AT, row_id(USER_B, "person"), "counterparty")
