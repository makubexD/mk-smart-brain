"""spec-api.md section 6.3: `POST /v1/items`."""

import json
import uuid

import pytest

import private_data
from api_client import request
from brain import lists
from seed import SEEDS
from test_api_done import (  # noqa: F401  fixtures
    app,
    assert_answer,
    clock,
    headers,
    read,
    refused,
)
from test_api_lists import make_key  # noqa: F401  fixture
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures

MISSING = {"error": "not_found"}


@pytest.fixture
def create(app, headers):
    def create(body, key="one", see_private=False):
        sent = headers(see_private) | {"content-type": "application/json", "idempotency-key": key}
        return request(app, "POST", "/v1/items", content=json.dumps(body), headers=sent)

    return create


def rows(admin, user, table="item"):
    query = f"SELECT count(*) FROM {table} WHERE user_id = %s"  # noqa: S608  a table named by a test
    return admin.execute(query, [user]).fetchone()[0]


def stored(admin, item_id):
    query = "SELECT title, note, category_id, project_id, urgent, is_private FROM item WHERE id = %s"
    return admin.execute(query, [item_id]).fetchone()


def test_a_plain_item_is_made(create, read, admin):
    response = create({"title": "Comprar arena"})

    made = response.json()
    assert response.status_code == 200, made
    assert set(made) == {"id", "version"}
    assert read(made["id"])["version"] == made["version"]
    assert stored(admin, made["id"]) == ("Comprar arena", None, None, None, False, False)


def test_every_field_is_taken(conn, user, create, admin):
    category = lists.add(conn, user, "category", "Hogar")
    project = lists.add(conn, user, "project", "Mudanza")
    body = {
        "title": "Comprar arena",
        "note": "La fina",
        "category_id": str(category),
        "project_id": str(project),
        "urgent": True,
        "private": True,
    }

    response = create(body, see_private=True)

    assert response.status_code == 200, response.json()
    assert stored(admin, response.json()["id"]) == ("Comprar arena", "La fina", category, project, True, True)


def test_a_blank_title_is_invalid(create, admin, user):
    assert_answer(create({"title": "   "}), 422, {"error": "invalid"})
    assert rows(admin, user) == 0


def test_an_archived_project_is_not_found(conn, user, create, admin):
    project = lists.add(conn, user, "project", "Mudanza")
    lists.archive(conn, user, "project", project, NOW)

    assert_answer(create({"title": "Comprar", "project_id": str(project)}), 404, MISSING)
    assert rows(admin, user) == 0


def test_a_key_that_sees_private_items_uses_a_private_only_category(conn, user, create, admin):
    data = private_data.make(conn, user, NOW)

    response = create({"title": "Comprar", "category_id": str(data.hidden.category)}, see_private=True)

    assert response.status_code == 200, response.json()
    assert stored(admin, response.json()["id"])[2] == data.hidden.category


@pytest.mark.parametrize("field", ["category_id", "project_id"])
@pytest.mark.parametrize("owner", ["private", "another"])
def test_an_entry_the_key_cannot_see_is_not_found(conn, user, create, admin, field, owner):
    other = user
    if owner == "another":
        other = uuid.uuid4()
        SEEDS["app_user"](admin, other)
    data = private_data.make(conn, other, NOW)
    # Public but not the user's own, so only the owner hides it.
    side = data.hidden if owner == "private" else data.shown
    entry = side.category if field == "category_id" else side.project
    before = rows(admin, user)

    assert_answer(create({"title": "Comprar", field: str(entry)}), 404, MISSING)
    assert rows(admin, user) == before


def test_private_needs_the_permission_and_stores_nothing(create, admin, user):
    assert_answer(create({"title": "Comprar", "private": True}), 403, {"error": "forbidden"})
    assert (rows(admin, user), rows(admin, user, "api_request")) == (0, 0)


def test_the_same_key_twice_makes_one_item(create, admin, user):
    first = create({"title": "Comprar"})
    again = create({"title": "Comprar"})

    assert (again.status_code, again.json()) == (200, first.json())
    assert rows(admin, user) == 1


def test_a_forgotten_request_makes_no_second_item(create, admin, user):
    create({"title": "Comprar"})
    admin.execute("DELETE FROM api_request WHERE user_id = %s", [user])

    assert_answer(create({"title": "Comprar"}), 409, refused("key_reused"))
    assert rows(admin, user) == 1


def test_a_blank_note_is_refused(create, admin, user):
    assert_answer(create({"title": "Uno", "note": "  "}), 422, {"error": "invalid"})
    assert rows(admin, user) == 0
