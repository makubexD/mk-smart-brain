"""spec-api.md section 6.3: `PUT /v1/items/{id}/waits-for`."""

import json
from datetime import timedelta

import pytest

from api_client import request
from brain import follow_up, states
from test_api_done import (  # noqa: F401  fixtures
    app,
    assert_answer,
    clock,
    create,
    headers,
    read,
)
from test_api_lists import make_key  # noqa: F401  fixture
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures

INVALID = {"error": "invalid"}


@pytest.fixture
def put(app, clock, headers, read):
    """With the item's version of now; the clock then moves on."""

    def put(item_id, awaited_id, key="one"):
        body = {"version": read(item_id)["version"], "item_id": None if awaited_id is None else str(awaited_id)}
        clock.advance(timedelta(seconds=1))
        sent = headers() | {"content-type": "application/json", "idempotency-key": key}
        return request(app, "PUT", f"/v1/items/{item_id}/waits-for", content=json.dumps(body), headers=sent)

    return put


def wait(admin, item_id):
    query = "SELECT waits_for_item_id, waits_since FROM follow_up WHERE item_id = %s"
    return admin.execute(query, [item_id]).fetchone()


def test_a_wait_is_set_and_stopped(conn, user, put, read, admin):
    item_id, awaited = create(conn, user), create(conn, user)

    response = put(item_id, awaited)
    waiting = wait(admin, item_id)
    stopped = put(item_id, None, key="two")

    assert response.status_code == 200, response.json()
    assert waiting[0] == awaited
    assert_answer(stopped, 200, {"id": str(item_id), "version": read(item_id)["version"]})
    assert wait(admin, item_id) == (None, None)


def test_the_same_wait_again_keeps_its_first_instant(conn, user, put, admin):
    item_id, awaited = create(conn, user), create(conn, user)
    put(item_id, awaited)
    first = wait(admin, item_id)

    put(item_id, awaited, key="two")

    assert wait(admin, item_id) == first


@pytest.mark.parametrize("how", ["itself", "a cycle", "a done item"])
def test_a_wait_that_cannot_be_is_refused(conn, user, put, admin, how):
    item_id, other = create(conn, user), create(conn, user)
    awaited = item_id if how == "itself" else other
    if how == "a cycle":
        follow_up.set_wait(conn, user, other, NOW, item_id)
    if how == "a done item":
        states.done(conn, user, other, "key", NOW)

    assert_answer(put(item_id, awaited), 422, INVALID)
    assert wait(admin, item_id) == (None, None)


def test_a_cycle_through_a_private_item_names_nothing(conn, user, put, admin):
    item_id, awaited = create(conn, user), create(conn, user)
    hidden = create(conn, user, is_private=True)
    follow_up.set_wait(conn, user, awaited, NOW, hidden)
    follow_up.set_wait(conn, user, hidden, NOW, item_id)

    assert_answer(put(item_id, awaited), 422, INVALID)
    assert wait(admin, item_id) == (None, None)


def test_a_private_target_is_not_found(conn, user, put, admin):
    item_id, hidden = create(conn, user), create(conn, user, is_private=True)

    assert_answer(put(item_id, hidden), 404, {"error": "not_found"})
    assert wait(admin, item_id) == (None, None)
