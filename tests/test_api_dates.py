"""spec-api.md section 6.3: `PUT` and `DELETE /v1/items/{id}/dates`."""

import json
from datetime import timedelta

import pytest

from api_client import request
from brain import follow_up, items
from test_api_done import (  # noqa: F401  fixtures
    TODAY,
    app,
    assert_answer,
    clock,
    create,
    headers,
    read,
)
from test_api_lists import make_key  # noqa: F401  fixture
from test_api_reschedule import LATER, repeating
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures

INVALID = {"error": "invalid"}


@pytest.fixture
def send(app, clock, headers, read):
    """With the item's version of now; the clock then moves on."""

    def send(method, item_id, key="one", **body):
        body["version"] = read(item_id)["version"]
        clock.advance(timedelta(seconds=1))
        sent = headers() | {"content-type": "application/json", "idempotency-key": key}
        return request(app, method, f"/v1/items/{item_id}/dates", content=json.dumps(body), headers=sent)

    return send


@pytest.fixture
def put(send):
    return lambda item_id, role, day: send("PUT", item_id, role=role, day=day.isoformat())


@pytest.fixture
def delete(send):
    return lambda item_id, role: send("DELETE", item_id, role=role)


def dates(admin, item_id):
    query = "SELECT role, first_day, last_day, at FROM item_date WHERE item_id = %s ORDER BY role"
    return {role: tuple(columns) for role, *columns in admin.execute(query, [item_id])}


def reminders(admin, item_id):
    return admin.execute("SELECT * FROM follow_up WHERE item_id = %s", [item_id]).fetchall()


def test_a_new_role_is_added(conn, user, put, read, admin):
    item_id = create(conn, user)

    response = put(item_id, "due", LATER)

    assert_answer(response, 200, {"id": str(item_id), "version": read(item_id)["version"]})
    assert dates(admin, item_id) == {"due": (LATER, LATER, None)}


def test_the_driving_date_is_moved(conn, user, put, admin):
    item_id = create(conn, user, due=TODAY)

    put(item_id, "due", LATER)

    assert dates(admin, item_id) == {"due": (LATER, LATER, None)}


@pytest.mark.parametrize("role", ["due", "start"])
def test_an_hour_is_kept(conn, user, put, admin, role):
    moment = NOW + timedelta(days=1)
    dated = {"due": items.Day(TODAY, TODAY), role: items.At(moment)}
    item_id = items.create(conn, user, NOW, "Foco", dates=dated).item_id

    put(item_id, role, moment.date() + timedelta(days=3))

    assert dates(admin, item_id)[role][2] == moment + timedelta(days=3)


@pytest.mark.parametrize("role", ["due", "start"])
def test_a_range_keeps_its_length(conn, user, put, admin, role):
    week = items.Day(TODAY, TODAY + timedelta(days=6))
    dated = {"due": items.Day(TODAY, TODAY), role: week}
    item_id = items.create(conn, user, NOW, "Foco", dates=dated).item_id

    put(item_id, role, LATER)

    assert dates(admin, item_id)[role][:2] == (LATER, LATER + timedelta(days=6))


def test_a_date_above_the_repeating_one_is_refused(conn, user, put, admin):
    item_id = items.create(conn, user, NOW, "Foco", dates={"on": items.Day(TODAY, TODAY)}).item_id
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "week")

    assert_answer(put(item_id, "due", LATER), 422, INVALID)
    assert list(dates(admin, item_id)) == ["on"]


def test_the_repeating_date_is_not_removed(conn, user, delete, admin):
    item_id = repeating(conn, user)

    assert_answer(delete(item_id, "due"), 422, INVALID)
    assert list(dates(admin, item_id)) == ["due"]


def test_a_date_is_removed(conn, user, delete, read, admin):
    item_id = create(conn, user, due=TODAY)

    response = delete(item_id, "due")

    assert_answer(response, 200, {"id": str(item_id), "version": read(item_id)["version"]})
    assert dates(admin, item_id) == {}


def test_removing_a_date_the_item_has_not_changes_nothing(conn, user, delete, read, admin):
    item_id = create(conn, user, due=TODAY)
    before = (read(item_id)["version"], reminders(admin, item_id))

    response = delete(item_id, "start")

    assert_answer(response, 200, {"id": str(item_id), "version": before[0]})
    assert reminders(admin, item_id) == before[1]


@pytest.mark.parametrize(
    "method, body",
    [
        ("PUT", {"role": "soon", "day": "2026-03-01"}),
        ("DELETE", {"role": "soon"}),
        ("PUT", {"role": "due", "day": "9001-01-01"}),
        ("PUT", {"role": "due"}),
    ],
)
def test_a_body_out_of_form_changes_nothing(conn, user, send, admin, method, body):
    item_id = create(conn, user, due=TODAY)

    assert_answer(send(method, item_id, **body), 422, INVALID)
    assert dates(admin, item_id) == {"due": (TODAY, TODAY, None)}
