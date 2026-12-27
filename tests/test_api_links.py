"""spec-api.md section 6.3: `PUT` and `DELETE /v1/items/{id}/links`."""

import json
import uuid
from datetime import timedelta

import pytest

from api_client import request
from brain import items, ledger, lists, states
from test_api_done import (  # noqa: F401  fixtures
    app,
    assert_answer,
    clock,
    create,
    headers,
    read,
)
from test_api_drop import marked
from test_api_lists import make_key  # noqa: F401  fixture
from test_messages import NOW, admin, conn, no_holidays, queue, user  # noqa: F401  fixtures

INVALID = {"error": "invalid"}
MISSING = {"error": "not_found"}


@pytest.fixture
def send(app, clock, headers, read):
    """With the item's version of now; the clock then moves on."""

    def send(method, item_id, other_id, key="one"):
        body = {"version": read(item_id)["version"], "item_id": str(other_id)}
        clock.advance(timedelta(seconds=1))
        sent = headers() | {"content-type": "application/json", "idempotency-key": key}
        return request(app, method, f"/v1/items/{item_id}/links", content=json.dumps(body), headers=sent)

    return send


def links(admin, user):
    query = "SELECT item_a, item_b FROM item_link WHERE user_id = %s"
    return [set(pair) for pair in admin.execute(query, [user]).fetchall()]


def held_money(conn, user):
    ana = lists.add(conn, user, "person", "Ana")
    item_id = create(conn, user, people=[(ana, "counterparty")])
    ledger.set_money(conn, user, item_id, NOW, "held", "PEN")
    return item_id


def test_items_are_linked_and_unlinked(conn, user, send, read, admin):
    item_id, other_id = create(conn, user), create(conn, user)

    linked = send("PUT", item_id, other_id)
    stored = links(admin, user)
    unlinked = send("DELETE", item_id, other_id, key="two")

    assert linked.status_code == 200, linked.json()
    assert stored == [{item_id, other_id}]
    assert_answer(unlinked, 200, {"id": str(item_id), "version": read(item_id)["version"]})
    assert links(admin, user) == []


@pytest.mark.parametrize("method, times", [("PUT", 1), ("DELETE", 0)])
def test_what_is_already_so_writes_nothing(conn, user, send, read, admin, method, times):
    item_id, other_id = create(conn, user), create(conn, user)
    if method == "PUT":
        items.link(conn, user, item_id, NOW, other_id)
    before = read(item_id)["version"]

    response = send(method, item_id, other_id)

    assert_answer(response, 200, {"id": str(item_id), "version": before})
    assert len(links(admin, user)) == times


def test_an_item_is_not_linked_to_itself(conn, user, send, admin):
    item_id = create(conn, user)

    assert_answer(send("PUT", item_id, item_id), 422, INVALID)
    assert links(admin, user) == []


@pytest.mark.parametrize("target", ["done", "held"])
def test_a_link_to_what_the_bot_does_not_offer_is_refused(conn, user, send, admin, target):
    item_id = create(conn, user)
    if target == "done":
        other_id = create(conn, user)
        states.done(conn, user, other_id, "key", NOW)
    else:
        other_id = held_money(conn, user)

    assert_answer(send("PUT", item_id, other_id), 422, INVALID)
    assert links(admin, user) == []


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
@pytest.mark.parametrize("target", ["private", "missing"])
def test_a_target_the_key_cannot_see_is_not_found(conn, user, send, admin, method, target):
    item_id = create(conn, user)
    other_id = create(conn, user, is_private=True) if target == "private" else uuid.uuid4()

    assert_answer(send(method, item_id, other_id), 404, MISSING)
    assert links(admin, user) == []


def test_a_link_marks_both_sent_messages(conn, user, send, admin, queue):
    pair = [create(conn, user), create(conn, user)]
    for item_id in pair:
        queue.send(queue.row(item_id))

    send("PUT", *pair)

    assert [marked(admin, item_id) for item_id in pair] == [1, 1]
