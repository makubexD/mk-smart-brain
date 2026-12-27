"""spec-api.md section 6.3: `PUT /v1/items/{id}/moment` and `/needs-home`."""

import json
from datetime import timedelta

import pytest

from api_client import request
from brain import availability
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
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures


@pytest.fixture
def put(app, clock, headers, read):
    """With the item's version of now; the clock then moves on."""

    def put(item_id, setting, key="one", **body):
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
