"""spec-api.md section 6.2: `POST /v1/items/{id}/reschedule`, `/skip-once` and `/swap-turn`."""

from datetime import timedelta

import pytest

from brain import follow_up, lists
from test_api_done import (  # noqa: F401  fixtures
    TODAY,
    app,
    assert_answer,
    bill,
    clock,
    create,
    headers,
    post,
    read,
    refused,
)
from test_api_lists import make_key  # noqa: F401  fixture
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures

LATER = TODAY + timedelta(days=3)


def one_off(conn, user):
    return create(conn, user, due=TODAY)


def repeating(conn, user):
    item_id = create(conn, user, due=TODAY)
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "week")
    return item_id


def taking_turns(conn, user):
    item_id = create(conn, user, people=[(lists.add(conn, user, "person", "Ana"), "with")])
    follow_up.set_turn(conn, user, item_id, NOW, 7)
    return item_id


def due_day(admin, item_id):
    query = "SELECT first_day FROM item_date WHERE item_id = %s AND role = 'due'"
    return admin.execute(query, [item_id]).fetchone()[0]


def anchor(admin, item_id):
    return admin.execute("SELECT turn_anchor FROM follow_up WHERE item_id = %s", [item_id]).fetchone()[0]


def answer(read, item_id, **made):
    return {"id": str(item_id), "version": read(item_id)["version"]} | made


@pytest.mark.parametrize("make", [one_off, repeating])
def test_an_item_moves_to_another_day(conn, user, admin, post, read, make):
    item_id = make(conn, user)

    response = post(item_id, "reschedule", day=LATER.isoformat())

    assert_answer(response, 200, answer(read, item_id, previous=TODAY.isoformat()))
    assert due_day(admin, item_id) == LATER


def test_an_item_with_no_date_had_no_day(conn, user, post, read):
    item_id = create(conn, user)

    response = post(item_id, "reschedule", day=LATER.isoformat())

    assert_answer(response, 200, answer(read, item_id, previous=None))


def test_a_day_past_the_next_occurrence_is_refused(conn, user, admin, post):
    item_id = repeating(conn, user)

    response = post(item_id, "reschedule", day=(TODAY + timedelta(days=7)).isoformat())

    assert_answer(response, 422, {"error": "invalid"})
    assert due_day(admin, item_id) == TODAY


def test_a_repeated_reschedule_gives_the_first_day(conn, user, post, read):
    item_id = create(conn, user, due=TODAY)
    version = read(item_id)["version"]

    first = post(item_id, "reschedule", version=version, day=LATER.isoformat())
    again = post(item_id, "reschedule", version=version, day=LATER.isoformat())

    assert first.json()["previous"] == TODAY.isoformat()
    assert_answer(again, 200, first.json())


def test_an_occurrence_is_skipped_once_for_one_key(conn, user, admin, post, read):
    item_id = repeating(conn, user)
    version = read(item_id)["version"]

    first = post(item_id, "skip-once", version=version)
    again = post(item_id, "skip-once", version=version)

    assert_answer(first, 200, answer(read, item_id))
    assert_answer(again, 200, first.json())
    assert due_day(admin, item_id) == TODAY + timedelta(days=7)


def test_what_does_not_repeat_is_not_skipped(conn, user, post):
    item_id = create(conn, user, due=TODAY)

    assert_answer(post(item_id, "skip-once"), 409, refused("not_repeating"))


def test_a_bill_is_not_skipped(conn, user, admin, post):
    item_id = bill(conn, user)

    assert_answer(post(item_id, "skip-once"), 422, {"error": "invalid"})
    assert due_day(admin, item_id) == TODAY


def test_the_turn_is_swapped_once_for_one_key(conn, user, admin, post, read):
    item_id = taking_turns(conn, user)
    version = read(item_id)["version"]

    first = post(item_id, "swap-turn", version=version)
    again = post(item_id, "swap-turn", version=version)

    assert_answer(first, 200, answer(read, item_id))
    assert_answer(again, 200, first.json())
    assert anchor(admin, item_id) == TODAY + timedelta(days=7)


def test_an_item_with_no_turns_has_none_to_swap(conn, user, post):
    item_id = create(conn, user)

    assert_answer(post(item_id, "swap-turn"), 409, refused("no_turns"))


@pytest.mark.parametrize("action", ["reschedule", "skip-once", "swap-turn"])
@pytest.mark.parametrize("how", ["done", "dropped"])
def test_a_closed_item_is_refused(conn, user, post, action, how):
    item_id = create(conn, user)
    post(item_id, "done" if how == "done" else "drop", key="first")
    body = {"day": LATER.isoformat()} if action == "reschedule" else {}

    assert_answer(post(item_id, action, **body), 409, refused("not_open", state=how))


@pytest.mark.parametrize("action", ["reschedule", "skip-once", "swap-turn"])
def test_a_private_item_is_not_found(conn, user, admin, post, action):
    hidden = create(conn, user, due=TODAY, is_private=True)
    body = {"day": LATER.isoformat()} if action == "reschedule" else {}

    response = post(hidden, action, version=NOW.isoformat(), **body)

    assert_answer(response, 404, {"error": "not_found"})
    assert due_day(admin, hidden) == TODAY
