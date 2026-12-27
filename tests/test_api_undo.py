"""spec-api.md section 6.2: `POST /v1/items/{id}/undo-done` and `undo-drop`."""

from datetime import timedelta

import pytest

from brain import states
from test_api_done import (  # noqa: F401  fixtures
    app,
    assert_answer,
    bill,
    clock,
    completions,
    create,
    entries,
    headers,
    post,
    read,
    with_money,
)
from test_api_lists import make_key  # noqa: F401  fixture
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures


@pytest.fixture
def undo_done(post):
    return lambda item_id, completion_id, key="undo", **given: post(
        item_id, "undo-done", key, completion_id=completion_id, **given
    )


@pytest.fixture
def undo_drop(post):
    return lambda item_id, key="undo", **given: post(item_id, "undo-drop", key, **given)


def assert_undone(response, read, item_id, changed=True):
    assert_answer(response, 200, {"id": str(item_id), "version": read(item_id)["version"], "changed": changed})


@pytest.mark.parametrize("kind", ["plain", "bill", "rest", "forgiven"])
def test_a_done_goes_back(conn, user, admin, post, read, undo_done, kind):
    make = {"plain": create, "bill": bill, "rest": with_money, "forgiven": with_money}[kind]
    item_id = make(conn, user)
    before = read(item_id)
    action, body = {
        "plain": ("done", {}),
        "bill": ("done", {"amount": "80"}),
        "rest": ("done", {"rest": "paid", "seen": 1}),
        "forgiven": ("drop", {"balance": "forgive", "seen": 1}),
    }[kind]
    completion_id = post(item_id, action, **body).json()["completion_id"]

    response = undo_done(item_id, completion_id)

    assert_undone(response, read, item_id)
    after = read(item_id)
    assert (after["state"], after["dates"], after["money"] and after["money"]["outstanding"]) == (
        "open",
        before["dates"],
        before["money"] and before["money"]["outstanding"],
    )


def test_a_drop_goes_back(conn, user, post, read, undo_drop):
    item_id = create(conn, user)
    post(item_id, "drop")

    assert_undone(undo_drop(item_id), read, item_id)
    assert read(item_id)["state"] == "open"


@pytest.mark.parametrize("action", ["done", "drop"])
def test_undone_twice_changes_nothing_the_second_time(conn, user, post, read, undo_done, undo_drop, action):
    item_id = create(conn, user)
    completion_id = post(item_id, action).json().get("completion_id")

    def undo(key):
        return undo_done(item_id, completion_id, key) if action == "done" else undo_drop(item_id, key)

    undo("first")

    assert_undone(undo("second"), read, item_id, changed=False)


def test_a_repeated_undo_gives_the_first_answer(conn, user, post, read, undo_drop):
    item_id = create(conn, user)
    post(item_id, "drop")
    version = read(item_id)["version"]

    first = undo_drop(item_id, version=version)

    assert first.json()["changed"] is True
    assert_answer(undo_drop(item_id, version=version), 200, first.json())


def test_a_completion_of_another_item_is_not_found(conn, user, admin, post, undo_done):
    item_id, other = create(conn, user), create(conn, user)
    completion_id = post(other, "done").json()["completion_id"]

    assert_answer(undo_done(item_id, completion_id), 404, {"error": "not_found"})
    assert len(completions(admin, other)) == 1


@pytest.mark.parametrize("action", ["undo-done", "undo-drop"])
def test_an_old_version_is_stale(conn, user, post, read, action):
    item_id = create(conn, user)
    old = read(item_id)["version"]
    completion_id = post(item_id, "done").json()["completion_id"]
    body = {"completion_id": completion_id} if action == "undo-done" else {}

    assert_answer(post(item_id, action, "undo", old, **body), 409, {"error": "stale"})
    assert read(item_id)["state"] == "done"


@pytest.mark.parametrize("action", ["undo-done", "undo-drop"])
def test_a_private_item_is_not_found(conn, user, admin, post, action):
    hidden = create(conn, user, is_private=True)
    states.done(conn, user, hidden, "bot", NOW)
    [(completion_id, _)] = completions(admin, hidden)
    body = {"completion_id": completion_id} if action == "undo-done" else {}

    response = post(hidden, action, version=(NOW + timedelta(days=1)).isoformat(), **body)

    assert_answer(response, 404, {"error": "not_found"})
    assert len(completions(admin, hidden)) == 1
