"""spec-api.md section 6.3: `PUT /v1/items/{id}/moment` and `/needs-home`."""

import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from api_client import request
from brain import availability, follow_up_store
from brain.api import shapes
from brain.db.session import as_user
from conftest import connect, wait_until_blocked
from seed import SEEDS
from test_api_done import (  # noqa: F401  fixtures
    TODAY,
    app,
    assert_answer,
    clock,
    create,
    headers,
    read,
)
from test_api_drop import marked
from test_api_lists import make_key  # noqa: F401  fixture
from test_delivery_send import channel  # noqa: F401  fixture
from test_messages import NOW, admin, conn, no_holidays, queue, user  # noqa: F401  fixtures


@pytest.fixture
def put(app, clock, headers, read):
    """With the item's version of now; the clock then moves on."""

    def put(item_id, setting, key="one", **body):
        if "version" not in body:
            body["version"] = read(item_id)["version"]
        clock.advance(timedelta(seconds=1))
        sent = headers() | {"content-type": "application/json", "idempotency-key": key}
        return request(app, "PUT", f"/v1/items/{item_id}/{setting}", content=json.dumps(body), headers=sent)

    return put


@pytest.mark.parametrize("moment", [*availability.MOMENTS, None])
def test_the_moment_is_set(conn, user, put, read, moment):
    item_id = create(conn, user)
    availability.set_moment(conn, user, NOW, item_id, "work" if moment != "work" else "free")

    response = put(item_id, "moment", moment=moment)

    assert_answer(response, 200, {"id": str(item_id), "version": read(item_id)["version"]})
    assert read(item_id)["moment"] == moment


@pytest.mark.parametrize("needs_home", [True, False, None])
def test_needs_home_is_set(conn, user, put, read, needs_home):
    item_id = create(conn, user)
    availability.set_needs_home(conn, user, NOW, item_id, needs_home is not True)

    response = put(item_id, "needs-home", needs_home=needs_home)

    assert response.status_code == 200, response.json()
    assert read(item_id)["needs_home"] is needs_home


@pytest.mark.parametrize(
    "setting, body",
    [("moment", {"moment": "night"}), ("moment", {}), ("needs-home", {"needs_home": "true"}), ("needs-home", {})],
)
def test_a_body_out_of_form_changes_nothing(conn, user, put, read, setting, body):
    item_id = create(conn, user)
    before = read(item_id)

    assert_answer(put(item_id, setting, **body), 422, {"error": "invalid"})
    assert read(item_id) == before


def test_the_same_choice_keeps_a_confirmed_trip_pause(conn, user, put, admin):
    item_id = create(conn, user, due=TODAY + timedelta(days=3))
    trip_id = availability.add_trip(conn, user, NOW, TODAY + timedelta(days=3), TODAY + timedelta(days=4)).id
    availability.set_needs_home(conn, user, NOW, item_id, True, trip_id, confirm=True)

    response = put(item_id, "needs-home", needs_home=True)

    assert response.status_code == 200, response.json()
    query = "SELECT confirmed_trip_id FROM item_availability WHERE item_id = %s"
    assert admin.execute(query, [item_id]).fetchone()[0] == trip_id


DUE = TODAY + timedelta(days=2)


def add_trip(conn, user_id, first_ahead=1, last_ahead=3) -> str:
    days = (TODAY + timedelta(days=first_ahead), TODAY + timedelta(days=last_ahead))
    return str(availability.add_trip(conn, user_id, NOW, *days).id)


def paused(conn, user_id, trip_id) -> list:
    return [each.item_id for each in availability.review(conn, user_id, NOW, uuid.UUID(trip_id)).paused]


@pytest.mark.parametrize("confirm_day", [None, DUE + timedelta(days=1)], ids=["no day", "another day"])
def test_a_dated_item_is_not_paused_until_its_day_is_named(conn, user, put, read, confirm_day):
    item_id, trip_id = create(conn, user, due=DUE), add_trip(conn, user)
    before = read(item_id)
    named = {} if confirm_day is None else {"confirm_day": str(confirm_day)}

    response = put(item_id, "needs-home", needs_home=True, trip_id=trip_id, **named)

    due = {"first": str(DUE), "last": str(DUE)}
    assert_answer(response, 409, {"error": "refused", "reason": "needs_confirmation", "due": due})
    assert read(item_id) == before


def test_the_dues_last_day_confirms_the_pause(conn, user, put, read):
    item_id, trip_id = create(conn, user, due=DUE), add_trip(conn, user)

    response = put(item_id, "needs-home", needs_home=True, trip_id=trip_id, confirm_day=str(DUE))

    assert_answer(response, 200, {"id": str(item_id), "version": read(item_id)["version"]})
    assert paused(conn, user, trip_id) == [item_id]


@pytest.mark.parametrize("due, needs_home", [(None, True), (DUE, False)], ids=["undated", "released"])
def test_no_day_is_named_for_what_asks_nothing(conn, user, put, read, due, needs_home):
    item_id, trip_id = create(conn, user, due=due), add_trip(conn, user)

    response = put(item_id, "needs-home", needs_home=needs_home, trip_id=trip_id)

    assert response.status_code == 200, response.json()
    assert read(item_id)["needs_home"] is needs_home


def test_a_day_without_a_trip_is_refused(conn, user, put):
    item_id = create(conn, user, due=DUE)

    response = put(item_id, "needs-home", needs_home=None, confirm_day=str(DUE))

    assert_answer(response, 422, {"error": "invalid"})


@pytest.mark.parametrize(
    "which, status, error",
    [("unknown", 404, "not_found"), ("another user's", 404, "not_found"), ("ended", 422, "invalid")],
)
def test_a_trip_that_cannot_be_chosen_in(conn, admin, user, put, read, which, status, error):
    item_id = create(conn, user)
    if which == "another user's":
        other = uuid.uuid4()
        SEEDS["app_user"](admin, other)
        trip_id = add_trip(conn, other)
    else:
        trip_id = str(uuid.uuid4()) if which == "unknown" else add_trip(conn, user, -3, -1)

    response = put(item_id, "needs-home", needs_home=True, trip_id=trip_id)

    assert_answer(response, status, {"error": error})
    assert read(item_id)["needs_home"] is None


def test_a_private_item_is_not_chosen_by_a_key_that_may_not_see_it(conn, admin, user, put):
    item_id, trip_id = create(conn, user), add_trip(conn, user)
    body = {"needs_home": True, "trip_id": trip_id}
    version = admin.execute("SELECT updated_at FROM item WHERE id = %s", [item_id]).fetchone()[0]
    admin.execute("UPDATE item SET is_private = true WHERE id = %s", [item_id])

    response = put(item_id, "needs-home", version=shapes.version(version), **body)

    assert_answer(response, 404, {"error": "not_found"})
    assert paused(conn, user, trip_id) == []


def test_a_choice_in_a_review_edits_the_sent_message(conn, admin, user, put, queue):
    item_id, trip_id = create(conn, user), add_trip(conn, user)
    queue.send(queue.row(item_id))

    assert put(item_id, "needs-home", needs_home=True, trip_id=trip_id).status_code == 200

    assert marked(admin, item_id) == 1


def test_a_choice_in_a_review_locks_the_schedule_before_the_item(database, conn, admin, user, put):
    item_id, trip_id = create(conn, user), add_trip(conn, user)
    # Read before the lock is taken: the request then only has to wait for it.
    version = shapes.version(admin.execute("SELECT updated_at FROM item WHERE id = %s", [item_id]).fetchone()[0])
    with connect(database, "app") as holder, ThreadPoolExecutor() as pool:
        with as_user(holder, user):
            follow_up_store.schedule_lock(holder, user)
            other = pool.submit(put, item_id, "needs-home", version=version, needs_home=True, trip_id=trip_id)
            wait_until_blocked(admin, other)
            # Fails at once if the request already holds the item. A later deadlock would not show: it is retried.
            holder.execute("SELECT 1 FROM item WHERE id = %s FOR NO KEY UPDATE NOWAIT", [item_id])

        assert other.result(timeout=10).status_code == 200
