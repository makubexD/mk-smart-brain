"""spec-api.md section 6.2: `POST /v1/items/{id}/snooze`, `/undo-snooze` and `/keep` (R6)."""

from datetime import timedelta

import pytest

from brain import follow_up
from test_api_done import (  # noqa: F401  fixtures
    TODAY,
    app,
    assert_answer,
    clock,
    create,
    headers,
    post,
    read,
    refused,
)
from test_api_lists import make_key  # noqa: F401  fixture
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures

# 23:30 in Lima: no free time starts later today.
END_OF_DAY = timedelta(hours=13, minutes=30)


@pytest.fixture
def snooze(post):
    return lambda item_id, choice, key="snooze", version=None, **body: post(
        item_id, "snooze", key, version, choice=choice, **body
    )


def stored(admin, item_id):
    query = "SELECT paused_until, snooze_count, snooze_revision FROM follow_up WHERE item_id = %s"
    return admin.execute(query, [item_id]).fetchone()


@pytest.mark.parametrize("choice", follow_up.SNOOZE_CHOICES)
def test_each_choice_holds_the_item(conn, user, admin, snooze, read, choice):
    item_id = create(conn, user)
    day = {"day": (TODAY + timedelta(days=3)).isoformat()} if choice == "date" else {}

    response = snooze(item_id, choice, **day)

    assert_answer(response, 200, {"id": str(item_id), "version": read(item_id)["version"], "ask": False})
    until, count, revision = stored(admin, item_id)
    assert until > NOW
    assert (count, revision) == (1, 1)


def test_the_third_snooze_asks(conn, user, snooze):
    item_id = create(conn, user)

    asked = [snooze(item_id, "tomorrow", key=f"snooze-{number}").json()["ask"] for number in range(3)]

    assert asked == [False, False, True]


def test_later_is_not_offered_at_the_end_of_the_day(conn, user, admin, clock, snooze):
    item_id = create(conn, user)
    clock.advance(END_OF_DAY)

    assert_answer(snooze(item_id, "later"), 409, refused("not_offered"))
    assert stored(admin, item_id)[1:] == (0, 0)


@pytest.mark.parametrize(
    "body",
    [
        {"choice": "date"},
        {"choice": "date", "day": TODAY.isoformat()},
        {"choice": "hour", "day": TODAY.isoformat()},
        {"choice": "week"},
    ],
)
def test_a_snooze_out_of_form_changes_nothing(conn, user, admin, post, body):
    item_id = create(conn, user)

    assert_answer(post(item_id, "snooze", **body), 422, {"error": "invalid"})
    assert stored(admin, item_id)[1:] == (0, 0)


@pytest.mark.parametrize("action", ["snooze", "keep"])
def test_a_done_item_is_refused(conn, user, post, action):
    item_id = create(conn, user)
    post(item_id, "done", key="first")
    body = {"choice": "hour"} if action == "snooze" else {}

    assert_answer(post(item_id, action, **body), 409, refused("not_open", state="done"))


def test_undo_gives_back_the_next_reminder(conn, user, admin, post, snooze, read):
    item_id = create(conn, user, due=TODAY + timedelta(days=3))
    before = follow_up.next_reminder(conn, user, item_id)
    snooze(item_id, "date", day=(TODAY + timedelta(days=5)).isoformat())
    assert follow_up.next_reminder(conn, user, item_id) != before

    response = post(item_id, "undo-snooze", "undo")

    assert_answer(response, 200, {"id": str(item_id), "version": read(item_id)["version"]})
    assert follow_up.next_reminder(conn, user, item_id) == before
    assert stored(admin, item_id)[:2] == (None, 0)


def test_what_is_not_snoozed_has_nothing_to_undo(conn, user, post):
    item_id = create(conn, user)

    assert_answer(post(item_id, "undo-snooze"), 409, refused("not_snoozed"))


def test_keep_ends_the_snooze_and_starts_the_count_over(conn, user, admin, post, snooze, read):
    item_id = create(conn, user)
    snooze(item_id, "tomorrow")

    response = post(item_id, "keep", "keep")

    assert_answer(response, 200, {"id": str(item_id), "version": read(item_id)["version"]})
    assert stored(admin, item_id)[:2] == (None, 0)


def test_the_same_snooze_twice_counts_once(conn, user, admin, snooze, read):
    item_id = create(conn, user)
    version = read(item_id)["version"]

    first = snooze(item_id, "tomorrow", version=version)
    again = snooze(item_id, "tomorrow", version=version)

    assert_answer(again, 200, first.json())
    assert stored(admin, item_id)[1:] == (1, 1)


@pytest.mark.parametrize("action", ["snooze", "undo-snooze", "keep"])
def test_a_private_item_is_not_found(conn, user, admin, post, action):
    hidden = create(conn, user, is_private=True)
    body = {"choice": "hour"} if action == "snooze" else {}

    response = post(hidden, action, version=NOW.isoformat(), **body)

    assert_answer(response, 404, {"error": "not_found"})
    assert stored(admin, hidden)[1:] == (0, 0)
