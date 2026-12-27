"""spec-api.md section 4: who a request is (R1, R2)."""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

import pytest
from fastapi import Depends, Request
from psycopg.conninfo import make_conninfo

from api_client import get, request, settings
from brain import api_keys
from brain.api import auth, database
from brain.api.app import create_app
from brain.clock import FixedClock
from brain.db.session import as_user
from conftest import PASSWORDS, USER_A, USER_B, connect
from seed import row_id

NOW = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def admin(seeded_database):
    with connect(seeded_database, "owner") as conn:
        yield conn


@pytest.fixture
def clock():
    return FixedClock(NOW)


@pytest.fixture
def opened():
    return []


@pytest.fixture
def app(seeded_database, clock, opened):
    dsn = make_conninfo(seeded_database, user="app", password=PASSWORDS["app"])
    open_one = database.opener(settings(app_dsn=dsn))

    def counted():
        opened.append(open_one())
        return opened[-1]

    app = create_app(counted, clock, settings())
    router = auth.v1_router()

    @router.get("/probe")
    def probe(request: Request, who: Annotated[auth.Caller, Depends(auth.caller)]) -> list:
        query = "SELECT DISTINCT user_id FROM item"
        rows = database.run(request, lambda conn: _as(conn, who.user_id, query))
        return [str(who.user_id), str(who.key_id), who.see_private, [str(row[0]) for row in rows]]

    app.include_router(router)
    return app


def _as(conn, user_id, query):
    with as_user(conn, user_id):
        return conn.execute(query).fetchall()


def make_key(admin, user_id=USER_A, name="visa", see_private=False) -> str:
    with as_user(admin, user_id):
        return api_keys.create_in(admin, user_id, NOW, name, see_private)


def probe(app, authorization=None, **options):
    headers = {} if authorization is None else {"authorization": authorization}
    return get(app, "/v1/probe", headers=headers, **options)


def used(admin, name="visa"):
    with as_user(admin, USER_A):
        return api_keys.find_in(admin, USER_A, name).last_used_at


def assert_unauthorized(response):
    assert (response.status_code, response.json()) == (401, {"error": "unauthorized"})


@pytest.mark.parametrize(
    "authorization",
    [
        None,
        "",
        "Bearer",
        "Bearer ",
        "Basic dXNlcjpwYXNz",
        "brain_" + "a" * 43,
        "Bearer brain_short",
        "Bearer brain_" + "a" * 43 + " x",
        "Token brain_" + "a" * 43,
    ],
)
def test_no_key_or_a_malformed_one_asks_no_database(app, opened, authorization):
    assert_unauthorized(probe(app, authorization))
    assert opened == []


def test_a_wrong_key(app):
    assert_unauthorized(probe(app, f"Bearer {api_keys.new_key()}"))


def test_a_revoked_key(app, admin):
    key = make_key(admin)
    with as_user(admin, USER_A):
        api_keys.revoke_in(admin, USER_A, NOW, api_keys.find_in(admin, USER_A, "visa").id)

    assert_unauthorized(probe(app, f"Bearer {key}"))


def test_the_key_of_a_disabled_user(app, admin):
    key = make_key(admin)
    with as_user(admin, USER_A):
        admin.execute("UPDATE app_user SET status = 'disabled' WHERE id = %s", [USER_A])

    assert_unauthorized(probe(app, f"Bearer {key}"))
    assert used(admin) is None


@pytest.mark.parametrize("scheme", ["Bearer", "bearer"])
def test_a_good_key_gives_its_user_and_what_it_sees(app, admin, opened, scheme):
    key = make_key(admin, see_private=True)

    response = probe(app, f"{scheme} {key}", params={"user_id": str(USER_B)})

    with as_user(admin, USER_A):
        key_id = api_keys.find_in(admin, USER_A, "visa").id
    assert response.json() == [str(USER_A), str(key_id), True, [str(USER_A)]]
    assert len(opened) == 1 and opened[0].closed


def test_the_use_is_written_once_a_minute(app, admin, clock):
    key = make_key(admin)

    for seconds, written in ((0, 0), (30, 0), (60, 0), (61, 61)):
        clock.set(NOW + timedelta(seconds=seconds))
        probe(app, f"Bearer {key}")
        assert used(admin) == NOW + timedelta(seconds=written)


def test_every_v1_route_needs_a_key(app):
    routes = [
        (method.upper(), path)
        for path, methods in app.openapi()["paths"].items()
        if path.startswith("/v1")
        for method in methods
    ]

    assert routes
    for method, path in routes:
        filled = path.replace("{item_id}", str(row_id(USER_A, "item"))).replace("{part_id}", str(uuid.uuid4()))
        assert_unauthorized(request(app, method, filled))


def test_the_logs_name_the_user_and_the_key_and_never_hold_the_key(app, admin, caplog):
    caplog.set_level(logging.DEBUG)
    key = make_key(admin)

    probe(app, f"Bearer {key}")
    probe(app, f"Bearer {key[:-1]}")
    probe(app, f"Bearer {api_keys.new_key()}")

    with as_user(admin, USER_A):
        key_id = api_keys.find_in(admin, USER_A, "visa").id
    formatter = logging.Formatter()
    text = "\n".join(formatter.format(record) for record in caplog.records)
    assert key[:-1] not in text
    assert f"request user={USER_A} key={key_id} method=GET route=/v1/probe status=200" in text
    assert "request user=- key=- method=GET route=/v1/probe status=401" in text
