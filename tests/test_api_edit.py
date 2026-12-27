"""spec-api.md section 6.3: `PATCH /v1/items/{id}`."""

import json
from datetime import timedelta

import pytest

from api_client import request
from brain import items, ledger, lists
from test_api_done import (  # noqa: F401  fixtures
    TODAY,
    app,
    assert_answer,
    clock,
    create,
    headers,
    read,
    refused,
)
from test_api_drop import marked
from test_api_lists import make_key  # noqa: F401  fixture
from test_messages import NOW, admin, conn, no_holidays, queue, user  # noqa: F401  fixtures

INVALID = {"error": "invalid"}


@pytest.fixture
def patch(app, clock, headers, read):
    """With the item's version of now, unless another is given; the clock then moves on."""

    def patch(item_id, key="one", version=None, see_private=False, **body):
        body["version"] = version or read(item_id)["version"]
        clock.advance(timedelta(seconds=1))
        sent = headers(see_private) | {"content-type": "application/json", "idempotency-key": key}
        return request(app, "PATCH", f"/v1/items/{item_id}", content=json.dumps(body), headers=sent)

    return patch


def stored(admin, item_id):
    query = "SELECT title, note, category_id, project_id, urgent, is_private FROM item WHERE id = %s"
    return admin.execute(query, [item_id]).fetchone()


def filed(conn, user, **fields):
    """An item with a note, a category and a project."""
    category = lists.add(conn, user, "category", "Hogar")
    project = lists.add(conn, user, "project", "Mudanza")
    item_id = create(conn, user, note="pan", category_id=category, project_id=project, **fields)
    return item_id, category, project


def test_every_field_is_changed(conn, user, patch, read, admin):
    item_id = create(conn, user)
    category = lists.add(conn, user, "category", "Hogar")
    project = lists.add(conn, user, "project", "Mudanza")

    response = patch(
        item_id,
        see_private=True,
        title="Comprar",
        note="La fina",
        category_id=str(category),
        project_id=str(project),
        urgent=True,
        private=True,
    )

    assert_answer(response, 200, {"id": str(item_id), "version": read(item_id)["version"]})
    assert stored(admin, item_id) == ("Comprar", "La fina", category, project, True, True)


def test_only_what_is_sent_changes(conn, user, patch, admin):
    item_id, category, project = filed(conn, user)

    patch(item_id, urgent=True)

    assert stored(admin, item_id) == ("Pagar luz", "pan", category, project, True, False)


def test_null_takes_away_the_note_the_category_and_the_project(conn, user, patch, admin):
    item_id, *_ = filed(conn, user)

    response = patch(item_id, note=None, category_id=None, project_id=None)

    assert response.status_code == 200, response.json()
    assert stored(admin, item_id)[1:4] == (None, None, None)


def test_null_for_what_the_item_has_not_changes_nothing(conn, user, patch, admin):
    item_id = create(conn, user)

    response = patch(item_id, category_id=None, project_id=None)

    assert response.status_code == 200, response.json()
    assert stored(admin, item_id)[2:4] == (None, None)


def test_a_line_is_added_once_for_one_key(conn, user, patch, read, admin):
    item_id = create(conn, user, note="pan")
    version = read(item_id)["version"]

    first = patch(item_id, version=version, add_note="leche")
    again = patch(item_id, version=version, add_note="leche")

    assert_answer(again, 200, first.json())
    assert stored(admin, item_id)[1] == "pan\nleche"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"note": "a", "add_note": "b"},
        {"note": None, "add_note": "b"},
        {"note": "  "},
        {"add_note": "  "},
        {"add_note": None},
        {"title": "  "},
        {"title": None},
        {"urgent": None},
        {"private": None},
    ],
)
def test_a_body_out_of_form_changes_nothing(conn, user, patch, admin, body):
    item_id = create(conn, user, note="pan")

    assert_answer(patch(item_id, see_private=True, **body), 422, INVALID)
    assert stored(admin, item_id)[:2] == ("Pagar luz", "pan")


def test_one_refused_field_leaves_all_unchanged(conn, user, patch, admin):
    item_id = create(conn, user)
    project = lists.add(conn, user, "project", "Mudanza")
    lists.archive(conn, user, "project", project, NOW)

    response = patch(item_id, title="Comprar", add_note="leche", project_id=str(project))

    assert_answer(response, 404, {"error": "not_found"})
    assert stored(admin, item_id)[:4] == ("Pagar luz", None, None, None)


@pytest.mark.parametrize("private", [True, False])
def test_private_needs_the_permission(conn, user, patch, admin, private):
    item_id = create(conn, user)

    assert_answer(patch(item_id, title="Comprar", private=private), 403, {"error": "forbidden"})
    assert stored(admin, item_id)[0] == "Pagar luz"


def test_an_old_version_is_stale(conn, user, patch, read):
    item_id = create(conn, user)
    old = read(item_id)["version"]
    patch(item_id, title="Uno")

    assert_answer(patch(item_id, key="two", version=old, title="Dos"), 409, {"error": "stale"})


@pytest.mark.parametrize("how", ["done", "dropped"])
def test_a_closed_item_is_not_edited(conn, user, patch, admin, how):
    item_id = create(conn, user, due=TODAY)
    if how == "done":
        ledger.done(conn, user, item_id, "bot", NOW)
    else:
        ledger.drop(conn, user, item_id, "bot", NOW)

    assert_answer(patch(item_id, title="Comprar"), 409, refused("not_open", state=how))
    assert stored(admin, item_id)[0] == "Pagar luz"


def test_a_private_item_is_not_found(conn, user, patch, admin):
    item_id = create(conn, user, is_private=True)

    assert_answer(patch(item_id, title="Comprar"), 404, {"error": "not_found"})
    assert stored(admin, item_id)[0] == "Pagar luz"


def test_a_rename_marks_the_sent_message(conn, user, patch, admin, queue):
    item_id = items.create(conn, user, NOW, "Pagar luz").item_id
    queue.send(queue.row(item_id))

    patch(item_id, title="Pagar agua")

    assert marked(admin, item_id) == 1
