"""spec-api.md section 6.3: `PUT` and `DELETE /v1/items/{id}/people`."""

import json
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest

import private_data
from api_client import request
from brain import follow_up, items, ledger, lists
from brain.db.session import as_user
from test_api_done import (  # noqa: F401  fixtures
    app,
    assert_answer,
    clock,
    create,
    headers,
    read,
    refused,
)
from test_api_lists import make_key  # noqa: F401  fixture
from test_api_reschedule import taking_turns
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures

INVALID = {"error": "invalid"}
MISSING = {"error": "not_found"}


@pytest.fixture
def send(app, clock, headers, read):
    """With the item's version of now; the clock then moves on."""

    def send(method, item_id, person_id, role, key="one", see_private=False):
        body = {"version": read(item_id)["version"], "person_id": str(person_id), "role": role}
        clock.advance(timedelta(seconds=1))
        sent = headers(see_private) | {"content-type": "application/json", "idempotency-key": key}
        return request(app, method, f"/v1/items/{item_id}/people", content=json.dumps(body), headers=sent)

    return send


def people(admin, item_id):
    query = "SELECT person_id, role FROM item_person WHERE item_id = %s"
    return set(admin.execute(query, [item_id]).fetchall())


def person(conn, user, name="Ana"):
    return lists.add(conn, user, "person", name)


def with_counterparty(conn, user, who, direction, **fields):
    item_id = create(conn, user, people=[(who, "counterparty")], **fields)
    ledger.set_money(conn, user, item_id, NOW, direction, "PEN")
    return item_id


@pytest.mark.parametrize("role", items.PERSON_ROLES)
def test_a_person_is_added_and_removed(conn, user, send, read, admin, role):
    item_id = create(conn, user)
    ana = person(conn, user)

    added = send("PUT", item_id, ana, role)
    held = people(admin, item_id)
    removed = send("DELETE", item_id, ana, role, key="two")

    assert added.status_code == 200, added.json()
    assert held == {(ana, role)}
    assert_answer(removed, 200, {"id": str(item_id), "version": read(item_id)["version"]})
    assert people(admin, item_id) == set()


def test_the_counterparty_of_money_is_replaced_and_not_removed(conn, user, send, admin):
    ana, rosa = person(conn, user), person(conn, user, "Rosa")
    item_id = with_counterparty(conn, user, ana, "owe")

    replaced = send("PUT", item_id, rosa, "counterparty")
    removed = send("DELETE", item_id, rosa, "counterparty", key="two")

    assert replaced.status_code == 200, replaced.json()
    assert_answer(removed, 409, refused("fixed"))
    assert people(admin, item_id) == {(rosa, "counterparty")}


def test_removing_a_person_the_item_has_not_changes_nothing(conn, user, send, read, admin):
    ana, rosa = person(conn, user), person(conn, user, "Rosa")
    item_id = with_counterparty(conn, user, ana, "owe")
    before = read(item_id)["version"]

    response = send("DELETE", item_id, rosa, "counterparty")

    assert_answer(response, 200, {"id": str(item_id), "version": before})
    assert people(admin, item_id) == {(ana, "counterparty")}


def test_removing_the_last_person_taking_turns_ends_the_turns(conn, user, send):
    item_id = taking_turns(conn, user)
    [ana] = lists.match(conn, user, "person", "Ana")

    response = send("DELETE", item_id, ana, "with")

    assert response.status_code == 200, response.json()
    with as_user(conn, user):
        assert follow_up.rhythm_in(conn, user, item_id).turns is None


@pytest.mark.parametrize("private", [False, True])
def test_held_money_of_a_person_who_has_some_is_refused(conn, user, send, admin, private):
    ana, rosa = person(conn, user), person(conn, user, "Rosa")
    first = with_counterparty(conn, user, ana, "held", is_private=private)
    ledger.record(conn, user, first, NOW, "principal", Decimal(10), "test:first")
    # A public use, so that the key sees the person.
    create(conn, user, people=[(ana, "with")])
    second = with_counterparty(conn, user, rosa, "held")

    response = send("PUT", second, ana, "counterparty")

    assert_answer(response, 409, refused("held_open", item_id=None if private else str(first)))
    assert people(admin, second) == {(rosa, "counterparty")}


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_a_person_only_private_items_use_is_not_found(conn, user, send, admin, method):
    data = private_data.make(conn, user, NOW)
    item_id = create(conn, user)

    assert_answer(send(method, item_id, data.hidden.person, "with"), 404, MISSING)
    assert people(admin, item_id) == set()


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_a_person_there_is_not_is_not_found(conn, user, send, method):
    assert_answer(send(method, create(conn, user), uuid.uuid4(), "with"), 404, MISSING)


def test_an_archived_person_is_not_added_but_is_removed(conn, user, send, admin):
    ana = person(conn, user)
    item_id = create(conn, user, people=[(ana, "with")])
    other = create(conn, user)
    lists.archive(conn, user, "person", ana, NOW)

    added = send("PUT", other, ana, "with")
    removed = send("DELETE", item_id, ana, "with", key="two")

    assert_answer(added, 404, MISSING)
    assert removed.status_code == 200, removed.json()
    assert people(admin, item_id) == people(admin, other) == set()


def test_an_unknown_role_is_invalid(conn, user, send):
    assert_answer(send("DELETE", create(conn, user), person(conn, user), "boss"), 422, INVALID)
