"""spec-api.md section 6.3: `POST /v1/items/{id}/entries`."""

from datetime import timedelta
from decimal import Decimal

import pytest

from brain import ledger
from test_api_done import (  # noqa: F401  fixtures
    TODAY,
    app,
    assert_answer,
    clock,
    completions,
    create,
    entries,
    headers,
    post,
    read,
    refused,
    with_money,
)
from test_api_drop import marked
from test_api_lists import make_key  # noqa: F401  fixture
from test_api_reschedule import repeating
from test_messages import NOW, admin, conn, no_holidays, queue, user  # noqa: F401  fixtures


@pytest.fixture
def add(post):
    def add(item_id, type="repayment", amount="40", key="one", **body):
        return post(item_id, "entries", key, type=type, amount=amount, **body)

    return add


def written(admin, item_id):
    return sorted((entry_type, amount) for entry_type, amount, _ in entries(admin, item_id))


def outstanding(conn, user, item_id):
    return ledger.balance(conn, user, item_id).outstanding


@pytest.mark.parametrize(
    "entry_type, left",
    [("principal", 130), ("repayment", 70), ("adjustment_up", 130), ("adjustment_down", 70), ("write_off", 70)],
)
def test_each_entry_of_a_debt_is_recorded(conn, user, admin, add, read, entry_type, left):
    item_id = with_money(conn, user)

    response = add(item_id, entry_type, "30")

    [entry_id] = [str(each.id) for each in ledger.history(conn, user, item_id) if each.amount == 30]
    version = read(item_id)["version"]
    assert_answer(response, 200, {"id": str(item_id), "version": version, "entry_id": entry_id, "completion_id": None})
    assert outstanding(conn, user, item_id) == left


def test_the_first_principal_is_recorded_on_its_day(conn, user, admin, add):
    item_id = create(conn, user)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")

    response = add(item_id, "principal", "25.50", currency="PEN", occurred_on=TODAY.isoformat())

    assert response.status_code == 200, response.json()
    assert entries(admin, item_id) == [("principal", Decimal("25.50"), TODAY)]


def test_a_repeating_bill_takes_no_typed_entry(conn, user, admin, add):
    item_id = repeating(conn, user)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")

    assert_answer(add(item_id, "principal", "5"), 409, refused("not_taken"))
    assert entries(admin, item_id) == []


@pytest.mark.parametrize(
    "above, expected",
    [
        ("raise", [("adjustment_up", 50), ("principal", 100), ("repayment", 150)]),
        ("rest", [("principal", 100), ("repayment", 100)]),
    ],
)
def test_a_payment_above_the_balance_is_asked_about_then_answered(conn, user, admin, add, above, expected):
    item_id = with_money(conn, user)

    asked = add(item_id, amount="150")
    answered = add(item_id, amount="150", key="two", above=above, seen=1)

    assert_answer(asked, 409, refused("above_balance", left="100.0000", currency="PEN"))
    assert answered.status_code == 200, answered.json()
    assert written(admin, item_id) == expected
    [(completion_id, _)] = completions(admin, item_id)
    assert answered.json()["completion_id"] == completion_id


def test_a_payment_that_settles_says_its_completion(conn, user, admin, add):
    item_id = with_money(conn, user)

    response = add(item_id, amount="100")

    [(completion_id, _)] = completions(admin, item_id)
    assert response.json()["completion_id"] == completion_id


@pytest.mark.parametrize("entry_type", ["principal", "adjustment_up"])
def test_only_some_entries_go_above_the_balance(conn, user, admin, add, entry_type):
    item_id = with_money(conn, user)

    assert_answer(add(item_id, entry_type, "150", above="rest", seen=1), 422, {"error": "invalid"})
    assert written(admin, item_id) == [("principal", 100)]


@pytest.mark.parametrize(
    "body",
    [
        {"above": "rest"},
        {"seen": 1},
        {"above": "rest", "seen": 1, "currency": "PEN"},
        {"above": "rest", "seen": 1, "occurred_on": TODAY.isoformat()},
        {"above": "all", "seen": 1},
        {"occurred_on": (TODAY + timedelta(days=1)).isoformat()},
        {"currency": "USD"},
    ],
)
def test_a_body_out_of_form_writes_nothing(conn, user, admin, add, body):
    item_id = with_money(conn, user)

    assert_answer(add(item_id, amount="150" if "above" in body else "40", **body), 422, {"error": "invalid"})
    assert written(admin, item_id) == [("principal", 100)]


def test_an_old_balance_is_not_answered(conn, user, admin, add):
    item_id = with_money(conn, user)

    response = add(item_id, amount="150", above="raise", seen=0)

    assert_answer(response, 409, refused("balance_changed", left="100.0000", currency="PEN"))
    assert written(admin, item_id) == [("principal", 100)]


def test_a_done_item_takes_no_entry(conn, user, add, post):
    item_id = create(conn, user)
    post(item_id, "done", key="first")

    assert_answer(add(item_id), 409, refused("not_open", state="done"))


@pytest.mark.parametrize("body, count", [({}, 2), ({"above": "raise", "seen": 1}, 3)])
def test_a_repeated_request_writes_once(conn, user, admin, post, read, body, count):
    item_id = with_money(conn, user)
    sent = {"type": "repayment", "amount": "150" if body else "40", "version": read(item_id)["version"]} | body

    first = post(item_id, "entries", **sent)
    again = post(item_id, "entries", **sent)

    assert first.status_code == 200, first.json()
    assert_answer(again, 200, first.json())
    assert len(entries(admin, item_id)) == count


def test_a_private_item_is_not_found(conn, user, admin, add):
    item_id = create(conn, user, is_private=True)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")

    assert_answer(add(item_id, "principal", "5"), 404, {"error": "not_found"})
    assert entries(admin, item_id) == []


def test_the_sent_message_is_marked(conn, user, admin, queue, add):
    item_id = with_money(conn, user)
    queue.send(queue.row(item_id))

    add(item_id)

    assert marked(admin, item_id) == 1
