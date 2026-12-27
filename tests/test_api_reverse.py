"""spec-api.md section 6.3: `POST /v1/entries/{id}/reverse`."""

import json
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest

from api_client import request
from brain import items, ledger, lists, states
from seed import SEEDS
from test_api_done import (  # noqa: F401  fixtures
    app,
    assert_answer,
    clock,
    create,
    entries,
    headers,
    read,
    refused,
    with_money,
)
from test_api_lists import make_key  # noqa: F401  fixture
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures

MISSING = {"error": "not_found"}


@pytest.fixture
def reverse(app, clock, headers, admin):
    """With the item's version of now; the clock then moves on."""

    def reverse(entry_id, key="one"):
        query = (
            "SELECT i.updated_at FROM item AS i JOIN ledger_entry AS e ON e.item_id = i.id AND e.user_id = i.user_id"
            " WHERE e.id = %s"
        )
        found = admin.execute(query, [entry_id]).fetchone()
        body = {"version": (found[0] if found else NOW).isoformat()}
        clock.advance(timedelta(seconds=1))
        sent = headers() | {"content-type": "application/json", "idempotency-key": key}
        return request(app, "POST", f"/v1/entries/{entry_id}/reverse", content=json.dumps(body), headers=sent)

    return reverse


def record(conn, user, item_id, entry_type, amount):
    key = f"test:{uuid.uuid4()}"
    return ledger.record(conn, user, item_id, NOW, entry_type, Decimal(amount), key).entry_id


def lent(conn, user, **fields):
    """A debt of 100 and the id of its principal."""
    item_id = create(conn, user, **fields)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    return item_id, record(conn, user, item_id, "principal", 100)


def kinds(admin, item_id):
    return sorted(entry_type for entry_type, _, _ in entries(admin, item_id))


def test_an_entry_of_an_open_item_is_reversed(conn, user, admin, reverse, read):
    item_id, principal = lent(conn, user)

    response = reverse(principal)

    [(reversal,)] = admin.execute("SELECT id FROM ledger_entry WHERE reverses_entry_id = %s", [principal]).fetchall()
    version = read(item_id)["version"]
    assert_answer(response, 200, {"id": str(item_id), "version": version, "entry_id": str(reversal)})


def test_reversing_the_payment_that_closed_an_item_opens_it(conn, user, reverse, read):
    item_id = with_money(conn, user)
    payment = record(conn, user, item_id, "repayment", 100)

    response = reverse(payment)

    assert response.status_code == 200, response.json()
    assert read(item_id)["state"] == "open"


def test_an_item_closed_otherwise_keeps_its_entries(conn, user, admin, reverse):
    item_id, principal = lent(conn, user)
    states.drop(conn, user, item_id, NOW)

    assert_answer(reverse(principal), 409, refused("not_reversible"))
    assert kinds(admin, item_id) == ["principal"]


def test_an_entry_is_reversed_once(conn, user, admin, reverse):
    item_id, principal = lent(conn, user)

    first = reverse(principal)
    again = reverse(principal, key="two")

    assert first.status_code == 200, first.json()
    assert_answer(again, 409, refused("already_reversed"))
    assert kinds(admin, item_id) == ["principal", "reversal"]


def test_a_repeated_request_reverses_once(conn, user, admin, app, clock, headers, read):
    item_id, principal = lent(conn, user)
    body = json.dumps({"version": read(item_id)["version"]})
    sent = headers() | {"content-type": "application/json", "idempotency-key": "one"}
    clock.advance(timedelta(seconds=1))

    first, again = (
        request(app, "POST", f"/v1/entries/{principal}/reverse", content=body, headers=sent) for _ in range(2)
    )

    assert first.status_code == 200, first.json()
    assert_answer(again, 200, first.json())
    assert kinds(admin, item_id) == ["principal", "reversal"]


def test_a_reversal_is_not_reversed(conn, user, reverse):
    _, principal = lent(conn, user)
    reversal = reverse(principal).json()["entry_id"]

    assert_answer(reverse(reversal, key="two"), 404, MISSING)


def test_a_reversal_that_would_pay_above_the_balance_is_refused(conn, user, admin, reverse):
    item_id, principal = lent(conn, user)
    record(conn, user, item_id, "repayment", 40)

    assert_answer(reverse(principal), 409, refused("above_balance", left="60.0000", currency="PEN"))
    assert kinds(admin, item_id) == ["principal", "repayment"]


@pytest.mark.parametrize("owner", ["private", "another", "none"])
def test_an_entry_the_key_cannot_see_is_not_found(conn, user, admin, reverse, owner):
    theirs = user
    if owner == "another":
        theirs = uuid.uuid4()
        SEEDS["app_user"](admin, theirs)
    item_id, principal = lent(conn, theirs, is_private=owner == "private")

    assert_answer(reverse(uuid.uuid4() if owner == "none" else principal), 404, MISSING)
    assert kinds(admin, item_id) == ["principal"]


def test_closed_held_money_is_not_reopened(conn, user, admin, reverse):
    """No entry closes held money, so a reversal never opens it beside the item that keeps the person's money now."""
    person_id = lists.add(conn, user, "person", "Ana")
    people = [(person_id, "counterparty")]

    def held():
        item_id = items.create(conn, user, NOW, "Guardado", people=people).item_id
        ledger.set_money(conn, user, item_id, NOW, "held", "PEN")
        return item_id

    first = held()
    principal = record(conn, user, first, "principal", 50)
    ledger.done(conn, user, first, "test:done", NOW, rest="paid", seen=1)
    held()

    assert_answer(reverse(principal), 409, refused("not_reversible"))
    assert kinds(admin, first) == ["principal", "repayment"]
