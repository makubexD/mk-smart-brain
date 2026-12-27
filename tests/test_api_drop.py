"""spec-api.md section 6.2: `POST /v1/items/{id}/drop`."""

from datetime import timedelta

import pytest

from brain import follow_up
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
from test_api_lists import make_key  # noqa: F401  fixture
from test_messages import NOW, admin, conn, no_holidays, queue, user  # noqa: F401  fixtures


@pytest.fixture
def drop(post):
    return lambda item_id, key="one", version=None, **body: post(item_id, "drop", key, version, **body)


def marked(admin, item_id):
    query = "SELECT count(*) FROM outbox WHERE item_id = %s AND stale_at IS NOT NULL"
    return admin.execute(query, [item_id]).fetchone()[0]


def waits_for(admin, item_id):
    return admin.execute("SELECT waits_for_item_id FROM follow_up WHERE item_id = %s", [item_id]).fetchone()[0]


def test_a_plain_item_is_dropped(conn, user, drop, read):
    item_id = create(conn, user)

    response = drop(item_id)

    now = read(item_id)
    assert now["state"] == "dropped"
    assert_answer(response, 200, {"id": str(item_id), "version": now["version"], "state": "dropped", "released": []})


@pytest.mark.parametrize("how", ["done", "dropped"])
def test_a_closed_item_is_not_dropped(conn, user, post, drop, how):
    item_id = create(conn, user)
    post(item_id, "done" if how == "done" else "drop", key="first")

    assert_answer(drop(item_id), 409, refused("not_open", state=how))


def test_a_balance_is_asked_about_and_then_kept(conn, user, admin, drop, read):
    item_id = with_money(conn, user)

    asked = drop(item_id)
    kept = drop(item_id, key="two", balance="keep")

    assert_answer(asked, 409, refused("has_balance", left="100.0000", currency="PEN"))
    assert (kept.status_code, kept.json()["state"]) == (200, "dropped")
    assert "completion_id" not in kept.json()
    assert [entry[0] for entry in entries(admin, item_id)] == ["principal"]


def test_a_forgiven_balance_closes_the_item_once(conn, user, admin, drop, read):
    item_id = with_money(conn, user)
    version = read(item_id)["version"]

    first = drop(item_id, version=version, balance="forgive", seen=1)
    again = drop(item_id, version=version, balance="forgive", seen=1)

    [(completion_id, _)] = completions(admin, item_id)
    assert (first.json()["state"], first.json()["completion_id"]) == ("done", completion_id)
    assert_answer(again, 200, first.json())
    assert [entry[0] for entry in entries(admin, item_id)] == ["principal", "write_off"]


@pytest.mark.parametrize(
    "body", [{"balance": "forgive"}, {"balance": "burn"}, {"seen": 1}, {"balance": "keep", "seen": 1}]
)
def test_a_drop_out_of_form_changes_nothing(conn, user, admin, drop, read, body):
    item_id = with_money(conn, user)

    assert_answer(drop(item_id, **body), 422, {"error": "invalid"})
    assert read(item_id)["state"] == "open"


def test_the_waiters_are_released_and_their_messages_marked(conn, user, admin, queue, drop):
    awaited, waiting = create(conn, user), create(conn, user, due=TODAY + timedelta(days=3))
    for item_id in (awaited, waiting):
        queue.send(queue.row(item_id))
    follow_up.set_wait(conn, user, waiting, NOW, awaited)
    admin.execute("UPDATE outbox SET stale_at = NULL")

    response = drop(awaited)

    assert response.json()["released"] == [str(waiting)]
    assert waits_for(admin, waiting) is None
    assert (marked(admin, awaited), marked(admin, waiting)) == (1, 1)


def test_a_private_waiter_is_released_and_not_named(conn, user, admin, drop, read):
    awaited, hidden = create(conn, user), create(conn, user, is_private=True)
    follow_up.set_wait(conn, user, hidden, NOW, awaited)
    version = read(awaited)["version"]

    first = drop(awaited, version=version)
    again = drop(awaited, version=version)

    assert first.json()["released"] == []
    assert again.json()["released"] == []
    assert str(hidden) not in first.text + again.text
    assert waits_for(admin, hidden) is None


def test_a_waiter_made_private_since_is_left_out_of_a_repeat(conn, user, admin, drop, read):
    awaited, waiting = create(conn, user), create(conn, user)
    follow_up.set_wait(conn, user, waiting, NOW, awaited)
    version = read(awaited)["version"]
    assert drop(awaited, version=version).json()["released"] == [str(waiting)]
    admin.execute("UPDATE item SET is_private = true WHERE id = %s", [waiting])

    assert drop(awaited, version=version).json()["released"] == []
