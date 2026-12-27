"""spec-api.md section 6.3: `PUT` and `DELETE /v1/items/{id}/money`."""

import json
from datetime import timedelta
from decimal import Decimal

import pytest

from api_client import request
from brain import items, ledger, lists, settings
from test_api_done import (  # noqa: F401  fixtures
    app,
    assert_answer,
    clock,
    create,
    headers,
    read,
    refused,
    with_money,
)
from test_api_lists import make_key  # noqa: F401  fixture
from test_api_reschedule import repeating
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures


@pytest.fixture
def send(app, clock, headers, read):
    """With the item's version of now; the clock then moves on."""

    def send(method, item_id, key="one", **body):
        body["version"] = read(item_id)["version"]
        clock.advance(timedelta(seconds=1))
        sent = headers() | {"content-type": "application/json", "idempotency-key": key}
        return request(app, method, f"/v1/items/{item_id}/money", content=json.dumps(body), headers=sent)

    return send


def record(conn, user, item_id):
    return ledger.balance(conn, user, item_id)


def has_money(admin, item_id):
    return admin.execute("SELECT count(*) FROM money WHERE item_id = %s", [item_id]).fetchone()[0] == 1


def empty_record(conn, user, direction="owe", currency="PEN", **fields):
    item_id = create(conn, user, **fields)
    ledger.set_money(conn, user, item_id, NOW, direction, currency)
    return item_id


def ok(response, read, item_id):
    assert_answer(response, 200, {"id": str(item_id), "version": read(item_id)["version"]})


def test_a_new_record_takes_the_default_currency(conn, user, send, read):
    item_id = create(conn, user)
    settings.registry.set_value(conn, user, "default_currency", "USD", NOW)

    ok(send("PUT", item_id, direction="owed"), read, item_id)

    found = record(conn, user, item_id)
    assert (found.direction, found.currency) == ("owed", "USD")


def test_a_currency_change_rewrites_the_only_principal(conn, user, send, read):
    item_id = with_money(conn, user)

    ok(send("PUT", item_id, direction="owe", currency="USD"), read, item_id)

    found = record(conn, user, item_id)
    assert (found.currency, found.outstanding) == ("USD", Decimal(100))


@pytest.mark.parametrize("currency", ["PEN", "USD"])
def test_a_direction_with_a_live_entry_is_refused(conn, user, send, read, currency):
    item_id = with_money(conn, user)
    before = read(item_id)

    response = send("PUT", item_id, direction="owed", currency=currency)

    assert_answer(response, 422, {"error": "invalid"})
    assert read(item_id) == before


def test_direction_and_currency_change_together_with_no_entry(conn, user, send, read):
    item_id = empty_record(conn, user)

    ok(send("PUT", item_id, direction="owed", currency="USD"), read, item_id)

    found = record(conn, user, item_id)
    assert (found.direction, found.currency) == ("owed", "USD")


def test_a_total_is_set_kept_and_cleared_on_an_advance(conn, user, send, read):
    item_id = empty_record(conn, user, "advance")

    ok(send("PUT", item_id, direction="advance", total="500"), read, item_id)
    assert record(conn, user, item_id).agreed_total == Decimal(500)

    ok(send("PUT", item_id, key="two", direction="advance"), read, item_id)
    assert record(conn, user, item_id).agreed_total == Decimal(500)

    ok(send("PUT", item_id, key="three", direction="advance", total=None), read, item_id)
    assert record(conn, user, item_id).agreed_total is None


def test_a_total_on_a_debt_is_refused(conn, user, send, read):
    item_id = create(conn, user)

    response = send("PUT", item_id, direction="owe", total="500")

    assert_answer(response, 409, refused("field_not_taken"))
    assert read(item_id)["money"] is None


def test_a_repeating_bill_takes_a_usual_amount(conn, user, send, read):
    item_id = repeating(conn, user)

    ok(send("PUT", item_id, direction="owe", usual="80.50"), read, item_id)

    assert record(conn, user, item_id).usual_amount == Decimal("80.50")


def test_held_money_for_a_person_who_has_some_is_refused(conn, user, send):
    person_id = lists.add(conn, user, "person", "Ana")
    people = [(person_id, "counterparty")]
    holder = items.create(conn, user, NOW, "Guardado", people=people).item_id
    ledger.set_money(conn, user, holder, NOW, "held", "PEN")
    item_id = create(conn, user, people=people)

    response = send("PUT", item_id, direction="held", currency="PEN")

    assert_answer(response, 409, refused("held_open", item_id=str(holder)))


def test_a_record_with_no_entry_is_removed(conn, user, admin, send, read):
    item_id = empty_record(conn, user)

    ok(send("DELETE", item_id), read, item_id)

    assert not has_money(admin, item_id)


def test_no_record_is_not_removed(conn, user, send):
    assert_answer(send("DELETE", create(conn, user)), 409, refused("no_money"))


@pytest.mark.parametrize("reversed_", [False, True])
def test_a_record_with_entries_stays(conn, user, admin, send, reversed_):
    item_id = with_money(conn, user)
    if reversed_:
        [entry] = ledger.history(conn, user, item_id)
        ledger.reverse(conn, user, entry.id, NOW, "test:reverse")

    assert_answer(send("DELETE", item_id), 409, refused("has_entries"))
    assert has_money(admin, item_id)
