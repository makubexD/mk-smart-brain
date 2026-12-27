"""spec-api.md section 6.3: `PUT` of an item's pace, repeat, ignored reminders and turns."""

import json
from datetime import timedelta

import pytest

from api_client import request
from brain import follow_up, ledger, lists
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

INVALID = {"error": "invalid"}


@pytest.fixture
def put(app, clock, headers, read):
    """With the item's version of now; the clock then moves on."""

    def put(item_id, setting, key="one", **body):
        body["version"] = read(item_id)["version"]
        clock.advance(timedelta(seconds=1))
        sent = headers() | {"content-type": "application/json", "idempotency-key": key}
        return request(app, "PUT", f"/v1/items/{item_id}/{setting}", content=json.dumps(body), headers=sent)

    return put


def with_someone(conn, user):
    return create(conn, user, people=[(lists.add(conn, user, "person", "Ana"), "with")])


@pytest.mark.parametrize(
    "setting, body, field, shown, cleared, after",
    [
        ("pace", {"every": 3, "unit": "day"}, "pace", {"every": 3, "unit": "day"}, {"every": None, "unit": None}, None),
        (
            "repeat",
            {"every": 2, "unit": "day", "from": "done", "up_to": 3},
            "repeat",
            {"every": 2, "unit": "day", "up_to": 3, "from": "done"},
            {"every": None, "unit": None},
            None,
        ),
        (
            "repeat",
            {"every": 1, "unit": "month", "from": "date"},
            "repeat",
            {"every": 1, "unit": "month", "up_to": None, "from": "date"},
            {"every": None, "unit": None},
            None,
        ),
        ("on-ignore", {"on_ignore": "never"}, "on_ignore", "never", {"on_ignore": None}, "ask"),
    ],
)
def test_a_setting_is_set_and_cleared(conn, user, put, read, setting, body, field, shown, cleared, after):
    item_id = create(conn, user, due=TODAY)

    response = put(item_id, setting, **body)
    found = read(item_id)
    again = put(item_id, setting, key="two", **cleared)

    assert_answer(response, 200, {"id": str(item_id), "version": found["version"]})
    assert found[field] == shown
    assert again.status_code == 200, again.json()
    assert read(item_id)[field] == after


def test_turns_are_set_and_ended(conn, user, put, read):
    item_id = with_someone(conn, user)

    response = put(item_id, "turns", days=7)
    turns = read(item_id)["turns"]
    ended = put(item_id, "turns", key="two", days=None)

    assert response.status_code == 200, response.json()
    assert turns["days"] == 7
    assert ended.status_code == 200, ended.json()
    assert read(item_id)["turns"] is None


def test_the_same_length_again_keeps_whose_turn_it_is(conn, user, put, read):
    item_id = with_someone(conn, user)
    follow_up.set_turn(conn, user, item_id, NOW, 7, TODAY - timedelta(days=9))
    before = read(item_id)["turns"]

    response = put(item_id, "turns", days=7)

    assert response.status_code == 200, response.json()
    assert read(item_id)["turns"] == before


@pytest.mark.parametrize(
    "setting, body",
    [
        ("pace", {"every": 3, "unit": "week"}),
        ("pace", {"every": 0, "unit": "day"}),
        ("pace", {"every": None, "unit": "day"}),
        ("pace", {"every": 3}),
        ("repeat", {"every": 1, "unit": "month"}),
        ("repeat", {"every": None, "unit": None, "from": "date"}),
        ("repeat", {"every": None, "unit": None, "up_to": 3}),
        ("repeat", {"every": None, "unit": "day"}),
        ("repeat", {"every": 1, "unit": "hour", "from": "date"}),
        ("repeat", {"every": 1, "unit": "day", "from": "later"}),
        ("repeat", {"every": 3, "unit": "day", "from": "done", "up_to": 2}),
        ("on-ignore", {"on_ignore": "shout"}),
        ("on-ignore", {}),
        ("turns", {"days": 0}),
        ("turns", {"days": "7"}),
        ("turns", {}),
    ],
)
def test_a_body_out_of_form_changes_nothing(conn, user, put, read, setting, body):
    item_id = with_someone(conn, user)
    before = read(item_id)

    assert_answer(put(item_id, setting, **body), 422, INVALID)
    assert read(item_id) == before


def test_money_does_not_repeat_from_when_it_is_done(conn, user, put, read):
    item_id = create(conn, user, due=TODAY)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")

    assert_answer(put(item_id, "repeat", every=1, unit="month", **{"from": "done"}), 422, INVALID)
    assert read(item_id)["repeat"] is None


def test_there_are_no_turns_with_nobody(conn, user, put):
    assert_answer(put(create(conn, user), "turns", days=7), 422, INVALID)
