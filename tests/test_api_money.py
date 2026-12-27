"""spec-api.md sections 5 and 6: money and the lists."""

from decimal import Decimal

import pytest

import private_data
from brain import items, ledger, lists
from test_api_lists import app, call, make_key  # noqa: F401  fixtures
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures


@pytest.fixture
def data(conn, user):
    return private_data.make(conn, user, NOW)


def answered(response):
    assert response.status_code == 200, response.json()
    return response.json()


def money_item(conn, user, title, direction, *entries):
    item_id = items.create(conn, user, NOW, title).item_id
    ledger.set_money(conn, user, item_id, NOW, direction, "PEN")
    for number, (entry_type, amount) in enumerate(entries):
        ledger.record(conn, user, item_id, NOW, entry_type, Decimal(amount), f"test:{item_id}:{number}")
    return item_id


def test_totals_and_open_balances_leave_held_money_and_zero_sums_out(conn, user, call):
    owed = money_item(conn, user, "Ana me debe", "owed", ("principal", 40))
    returned = money_item(conn, user, "Adelanto", "advance", ("principal", 50), ("repayment", 50))
    unknown = money_item(conn, user, "Sin monto", "owe")
    money_item(conn, user, "Guardado", "held", ("principal", 70))

    found = answered(call("money"))

    assert found["totals"] == [{"direction": "owed", "currency": "PEN", "amount": "40.0000"}]
    assert found["without_amount"] == [str(unknown)]
    outstanding = {row["item_id"]: row["outstanding"] for row in found["open"]["items"]}
    assert set(outstanding) == {str(owed), str(returned), str(unknown)}
    assert outstanding[str(unknown)] is None
    assert found["open"]["total"] == 3


def test_open_balances_are_paged(conn, user, call):
    made = {str(money_item(conn, user, title, "owe", ("principal", 1))) for title in ("Uno", "Dos")}

    pages = [answered(call("money", limit=1, offset=offset))["open"] for offset in (0, 1)]

    assert {row["item_id"] for page in pages for row in page["items"]} == made
    assert [(page["total"], page["limit"], page["offset"]) for page in pages] == [(2, 1, 0), (2, 1, 1)]


def test_private_money_needs_a_key_that_sees_it(data, call):
    without = answered(call("money"))
    seen = answered(call("money", see_private=True))

    assert [row["amount"] for row in without["totals"]] == ["100.0000"]
    assert [row["amount"] for row in seen["totals"]] == ["130.0000"]
    assert str(data.hidden.item) not in str(without)
    assert str(data.hidden.item) in str(seen["open"])


def test_held_money_has_the_persons_name(conn, user, data, call):
    shown, hidden = private_data.add_held(conn, user, NOW, data)

    without = answered(call("money/held"))
    seen = answered(call("money/held", see_private=True))

    assert without["items"] == [
        {"item_id": str(shown), "name": "Ana", "currency": "PEN", "outstanding": "50.0000", "missing": False}
    ]
    assert {row["item_id"]: row["name"] for row in seen["items"]} == {str(shown): "Ana", str(hidden): "Rosa"}


@pytest.mark.parametrize(
    ("path", "public", "private"),
    [("categories", "Casa", "Cuidado"), ("projects", "Obra", "Salud"), ("people", "Ana", "Rosa")],
)
def test_a_list_leaves_the_private_names_out(data, call, path, public, private):
    without = answered(call(path))
    seen = answered(call(path, see_private=True))

    assert [entry["name"] for entry in without["items"]] == [public]
    assert {entry["name"] for entry in seen["items"]} == {public, private}
    assert (without["total"], seen["total"]) == (1, 2)


def test_a_person_has_their_details_and_an_archived_one_is_left_out(conn, user, call):
    person = lists.add(conn, user, "person", "Ana", words=["Anita"])
    lists.edit_person(conn, user, person, phone="987654321", note="Vecina")
    lists.archive(conn, user, "person", lists.add(conn, user, "person", "Beto"), NOW)

    assert answered(call("people"))["items"] == [
        {
            "id": str(person),
            "name": "Ana",
            "also_called": ["Anita"],
            "phone": "987654321",
            "telegram_username": None,
            "note": "Vecina",
        }
    ]
