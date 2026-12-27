"""spec-api.md section 6.3: `POST /v1/categories`, `/projects` and `/people`."""

import json
import uuid

import pytest

from api_client import request
from brain import lists
from test_api_done import app, assert_answer, clock, create, headers  # noqa: F401  fixtures
from test_api_lists import make_key  # noqa: F401  fixture
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures

KINDS = {"category": "categories", "project": "projects", "person": "people"}
INVALID = {"error": "invalid"}


@pytest.fixture
def add(app, headers):
    def add(kind, key="one", **body):
        sent = headers() | {"content-type": "application/json", "idempotency-key": key}
        return request(app, "POST", f"/v1/{KINDS[kind]}", content=json.dumps(body), headers=sent)

    return add


def named(admin, user, kind):
    query = f"SELECT id, name FROM {kind} WHERE user_id = %s AND name = 'Obra'"  # noqa: S608  a kind of the test
    return [str(row[0]) for row in admin.execute(query, [user])]


def used_by_a_private_item(conn, user, kind):
    entry_id = lists.add(conn, user, kind, "Obra")
    field = {"category": "category_id", "project": "project_id"}.get(kind)
    fields = {field: entry_id} if field else {"people": [(entry_id, "with")]}
    create(conn, user, is_private=True, **fields)
    return entry_id


@pytest.mark.parametrize("kind", KINDS)
def test_a_new_name_is_added(admin, user, add, kind):
    response = add(kind, name="Obra")

    [entry_id] = named(admin, user, kind)
    assert_answer(response, 200, {"id": entry_id})


@pytest.mark.parametrize("kind", KINDS)
def test_an_existing_name_gives_its_entry(conn, user, add, kind):
    entry_id = lists.add(conn, user, kind, "Obra")

    assert_answer(add(kind, name="obra"), 200, {"id": str(entry_id)})


@pytest.mark.parametrize("kind", ["project", "person"])
def test_an_archived_entry_is_restored(conn, user, admin, add, kind):
    entry_id = lists.add(conn, user, kind, "Obra")
    lists.archive(conn, user, kind, entry_id, NOW)

    assert_answer(add(kind, name="Obra"), 200, {"id": str(entry_id)})
    query = f"SELECT archived_at FROM {kind} WHERE id = %s"  # noqa: S608  a kind of the test
    assert admin.execute(query, [entry_id]).fetchone()[0] is None


def test_a_name_of_several_people_asks_which(conn, user, add):
    first = lists.add(conn, user, "person", "Ana")
    second = lists.add(conn, user, "person", "Ana Torres", words=["Ana"])

    asked = add("person", name="Ana")

    assert (asked.status_code, asked.json()["reason"]) == (409, "several_people")
    assert set(asked.json()["people"]) == {str(first), str(second)}
    assert_answer(add("person", key="two", name="Ana", choice=str(second)), 200, {"id": str(second)})


@pytest.mark.parametrize("kind", KINDS)
def test_a_name_only_private_items_use_is_refused_with_no_id(conn, user, add, kind):
    used_by_a_private_item(conn, user, kind)

    assert_answer(add(kind, name="Obra"), 422, INVALID)


def test_an_archived_private_project_stays_archived(conn, user, admin, add):
    entry_id = used_by_a_private_item(conn, user, "project")
    lists.archive(conn, user, "project", entry_id, NOW)

    assert_answer(add("project", name="Obra"), 422, INVALID)
    assert admin.execute("SELECT archived_at FROM project WHERE id = %s", [entry_id]).fetchone()[0] is not None


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("name", ["   ", "a" * (lists.MAX_NAME + 1)])
def test_a_name_out_of_form_adds_nothing(admin, user, add, kind, name):
    assert_answer(add(kind, name=name), 422, INVALID)
    query = f"SELECT count(*) FROM {kind} WHERE user_id = %s"  # noqa: S608  a kind of the test
    assert admin.execute(query, [user]).fetchone()[0] == 0


def test_only_a_person_is_chosen(add):
    assert_answer(add("project", name="Obra", choice=str(uuid.uuid4())), 422, INVALID)


@pytest.mark.parametrize("kind", KINDS)
def test_the_same_key_twice_adds_one(admin, user, add, kind):
    first = add(kind, name="Obra")
    again = add(kind, name="Obra")

    assert_answer(again, 200, first.json())
    assert len(named(admin, user, kind)) == 1
