"""spec-api.md section 6.3: `POST /v1/money/held`."""

import json
import uuid

import pytest

from api_client import request
from brain import items, ledger, lists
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
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures


@pytest.fixture
def keep(app, headers):
    def keep(key="one", **body):
        sent = headers() | {"content-type": "application/json", "idempotency-key": key}
        return request(app, "POST", "/v1/money/held", content=json.dumps(body), headers=sent)

    return keep


def people(admin, user):
    query = "SELECT name, archived_at IS NOT NULL FROM person WHERE user_id = %s ORDER BY name"
    return admin.execute(query, [user]).fetchall()


def count(admin, user):
    return admin.execute("SELECT count(*) FROM item WHERE user_id = %s", [user]).fetchone()[0]


def person(conn, user, **fields):
    return lists.add(conn, user, "person", "Ana", **fields)


def holder(conn, user, person_id, **fields):
    people = [(person_id, "counterparty")]
    item_id = items.create(conn, user, NOW, "Guardado", people=people, **fields).item_id
    ledger.set_money(conn, user, item_id, NOW, "held", "PEN")
    return item_id


def test_a_new_name_gets_a_person_and_an_item(conn, user, admin, keep, read):
    response = keep(person="Ana")

    assert response.status_code == 200, response.json()
    item = read(response.json()["id"])
    assert response.json() == {"id": item["id"], "version": item["version"]}
    assert (item["title"], item["money"]["direction"]) == ("Dinero de Ana", "held")
    assert people(admin, user) == [("Ana", False)]


@pytest.mark.parametrize("by", ["person", "person_id"])
def test_a_person_with_held_money_gets_their_item(conn, user, admin, keep, by):
    ana = person(conn, user)
    item_id = holder(conn, user, ana)

    response = keep(**{by: str(ana) if by == "person_id" else "Ana"})

    assert (response.status_code, response.json()["id"]) == (200, str(item_id))
    assert count(admin, user) == 1


@pytest.mark.parametrize("by", ["person", "person_id"])
def test_an_archived_person_is_restored(conn, user, admin, keep, by):
    ana = person(conn, user)
    lists.archive(conn, user, "person", ana, NOW)

    response = keep(**{by: str(ana) if by == "person_id" else "Ana"})

    assert response.status_code == 200, response.json()
    assert people(admin, user) == [("Ana", False)]


def test_a_name_of_several_people_asks_which(conn, user, keep, read):
    first = person(conn, user)
    second = lists.add(conn, user, "person", "Ana Torres", words=["Ana"])

    asked = keep(person="Ana")
    chosen = keep(key="two", person="Ana", choice=str(second))

    assert (asked.status_code, asked.json()["reason"]) == (409, "several_people")
    assert set(asked.json()["people"]) == {str(first), str(second)}
    assert chosen.status_code == 200, chosen.json()
    assert read(chosen.json()["id"])["title"] == "Dinero de Ana Torres"


def test_a_private_holder_is_not_named_and_nothing_is_added(conn, user, admin, keep):
    ana = person(conn, user)
    create(conn, user, people=[(ana, "with")])  # a public use, so that the key sees them
    lists.archive(conn, user, "person", ana, NOW)
    holder(conn, user, ana, is_private=True)

    response = keep(person="Ana")

    assert_answer(response, 409, refused("held_open", item_id=None))
    assert people(admin, user) == [("Ana", True)]
    assert count(admin, user) == 2


def test_a_name_only_hidden_people_have_is_refused(conn, user, admin, keep):
    holder(conn, user, person(conn, user), is_private=True)

    assert_answer(keep(person="Ana"), 422, {"error": "invalid"})
    assert people(admin, user) == [("Ana", False)]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"person": "Ana", "person_id": str(uuid.uuid4())},
        {"person_id": str(uuid.uuid4()), "choice": str(uuid.uuid4())},
    ],
)
def test_a_body_out_of_form_adds_nothing(conn, user, admin, keep, body):
    assert_answer(keep(**body), 422, {"error": "invalid"})
    assert (people(admin, user), count(admin, user)) == ([], 0)


def test_the_same_key_twice_makes_one_item(conn, user, admin, keep):
    first = keep(person="Ana")
    again = keep(person="Ana")

    assert first.status_code == 200, first.json()
    assert_answer(again, 200, first.json())
    assert count(admin, user) == 1


def test_a_forgotten_request_is_not_run_again(conn, user, admin, keep):
    keep(person="Ana")
    admin.execute("DELETE FROM api_request WHERE user_id = %s", [user])

    assert_answer(keep(person="Ana"), 409, refused("key_reused"))
    assert count(admin, user) == 1
