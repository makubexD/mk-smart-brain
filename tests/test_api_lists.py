"""spec-api.md sections 4, 5 and 6: `/v1/today` and `/v1/items`."""

import uuid
from datetime import datetime, timedelta

import pytest
from psycopg.conninfo import make_conninfo

import private_data
from api_client import get, settings
from brain import api_keys, items, lists, states
from brain.api import database as api_database
from brain.api.app import create_app
from brain.clock import FixedClock
from brain.db.session import as_user
from conftest import PASSWORDS, connect
from seed import SEEDS
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures

TODAY = NOW.date()
MISSING = {"error": "not_found"}


@pytest.fixture
def app(database):
    dsn = make_conninfo(database, user="app", password=PASSWORDS["app"])
    configured = settings(app_dsn=dsn)
    return create_app(api_database.opener(configured), FixedClock(NOW), configured)


@pytest.fixture
def make_key(database):
    def make(user_id, see_private=False):
        with connect(database, "owner") as owner, as_user(owner, user_id):
            return api_keys.create_in(owner, user_id, NOW, f"key {see_private}", see_private)

    return make


@pytest.fixture
def call(app, make_key, user):
    keys = {}

    def fetch(path, see_private=False, **params):
        if see_private not in keys:
            keys[see_private] = make_key(user, see_private)
        headers = {"authorization": f"Bearer {keys[see_private]}"}
        return get(app, f"/v1/{path}", headers=headers, params=params)

    return fetch


def create(conn, user, title, due=None, **fields):
    dates = {"due": items.Day(due, due)} if due else None
    return items.create(conn, user, NOW, title, dates=dates, **fields).item_id


def found(response):
    assert response.status_code == 200, response.json()
    return [item["id"] for item in response.json()["items"]]


def test_an_item_has_its_fields(conn, user, call):
    person = lists.add(conn, user, "person", "Ana")
    project = lists.add(conn, user, "project", "Obra")
    category = lists.add(conn, user, "category", "Casa")
    item_id = create(
        conn,
        user,
        "Pagar luz",
        TODAY - timedelta(days=1),
        urgent=True,
        project_id=project,
        category_id=category,
        people=[(person, "with")],
    )
    instant = NOW + timedelta(hours=2)
    timed = items.create(conn, user, NOW, "Cita", dates={"on": items.At(instant)}).item_id

    answer = call("items").json()

    yesterday = (TODAY - timedelta(days=1)).isoformat()
    by_id = {item["id"]: item for item in answer["items"]}
    assert by_id[str(item_id)] == {
        "id": str(item_id),
        "version": by_id[str(item_id)]["version"],
        "title": "Pagar luz",
        "state": "open",
        "dates": {"due": {"first": yesterday, "last": yesterday}},
        "urgent": True,
        "private": False,
        "overdue": True,
        "category_id": str(category),
        "project_id": str(project),
        "people": [{"id": str(person), "role": "with"}],
    }
    at = by_id[str(timed)]["dates"]["on"]["at"]
    assert datetime.fromisoformat(at) == instant
    assert datetime.fromisoformat(at).utcoffset() is not None
    assert datetime.fromisoformat(by_id[str(item_id)]["version"]) == NOW


def test_today_holds_what_is_due_and_not_what_is_later(conn, user, call):
    due = create(conn, user, "Hoy", TODAY)
    create(conn, user, "Luego", TODAY + timedelta(days=30))

    answer = call("today")

    assert found(answer) == [str(due)]
    assert (answer.json()["total"], answer.json()["limit"], answer.json()["offset"]) == (1, 50, 0)


@pytest.mark.parametrize("kind", ["category", "project", "person"])
def test_a_filter_by_an_entry(conn, user, call, kind):
    entry = lists.add(conn, user, kind, "Uno")
    fields = {"people": [(entry, "with")]} if kind == "person" else {f"{kind}_id": entry}
    wanted = create(conn, user, "Con", **fields)
    create(conn, user, "Sin")

    assert found(call("items", **{f"{kind}_id": str(entry)})) == [str(wanted)]


@pytest.mark.parametrize("state", ["done", "dropped"])
def test_a_filter_by_state(conn, user, call, state):
    closed = create(conn, user, "Ya")
    create(conn, user, "Aún")
    if state == "done":
        states.done(conn, user, closed, "test", NOW)
    else:
        states.drop(conn, user, closed, NOW)

    assert found(call("items", state=state)) == [str(closed)]


def test_a_filter_by_days(conn, user, call):
    inside = create(conn, user, "Dentro", TODAY + timedelta(days=2))
    create(conn, user, "Fuera", TODAY + timedelta(days=9))
    days = {"from": TODAY.isoformat(), "to": (TODAY + timedelta(days=3)).isoformat()}

    assert found(call("items", **days)) == [str(inside)]


def test_limit_and_offset_page_the_list_and_total_counts_it(conn, user, call):
    made = [str(create(conn, user, f"Cosa {n}", TODAY + timedelta(days=n))) for n in range(3)]

    answer = call("items", limit=2, offset=1)

    assert found(answer) == made[1:]
    assert (answer.json()["total"], answer.json()["limit"], answer.json()["offset"]) == (3, 2, 1)


@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("items", {"from": "2026-03-01"}),
        ("items", {"to": "2026-03-01"}),
        ("items", {"from": "2026-03-02", "to": "2026-03-01"}),
        # Both bounds, so that only the way they are written is wrong.
        ("items", {"from": "1700000000", "to": "1700000000"}),
        ("items", {"from": "2026-03-01T00:00:00", "to": "2026-03-02"}),
        ("items", {"state": "closed"}),
        ("items", {"state": "todo"}),
        ("items", {"category_id": "casa"}),
        ("items", {"limit": 201}),
        ("items", {"limit": 0}),
        ("items", {"offset": -1}),
        ("items", {"offset": 2**63}),
        ("today", {"limit": 201}),
    ],
)
def test_a_value_that_cannot_be_accepted(call, path, params):
    answer = call(path, **params)

    assert (answer.status_code, answer.json()) == (422, {"error": "invalid"})


@pytest.mark.parametrize("path", ["items", "today"])
def test_a_private_item_needs_a_key_that_sees_it(conn, user, call, path):
    data = private_data.make(conn, user, NOW)
    hidden = str(data.hidden.item)

    without = call(path)
    seen = call(path, see_private=True)

    assert str(data.shown.item) in found(without)
    assert hidden not in found(without)
    assert hidden in found(seen)
    assert seen.json()["total"] == without.json()["total"] + 1
    assert next(item for item in seen.json()["items"] if item["id"] == hidden)["private"] is True


@pytest.mark.parametrize("kind", ["category", "project", "person"])
def test_a_filter_by_a_hidden_name(conn, user, call, kind):
    data = private_data.make(conn, user, NOW)
    params = {f"{kind}_id": str(getattr(data.hidden, kind))}

    without = call("items", **params)

    assert (without.status_code, without.json()) == (404, MISSING)
    assert found(call("items", see_private=True, **params)) == [str(data.hidden.item)]


@pytest.mark.parametrize("see_private", [False, True])
@pytest.mark.parametrize("kind", ["category", "project", "person"])
def test_a_filter_by_an_unknown_or_another_users_entry(admin, conn, call, kind, see_private):
    other = uuid.uuid4()
    SEEDS["app_user"](admin, other)
    theirs = lists.add(conn, other, kind, "Suyo")

    for entry_id in (uuid.uuid4(), theirs):
        answer = call("items", see_private=see_private, **{f"{kind}_id": str(entry_id)})
        assert (answer.status_code, answer.json()) == (404, MISSING)
