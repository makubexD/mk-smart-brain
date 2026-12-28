"""spec-api.md section 7, the reading half: R3, R4 and R13."""

import pytest

import private_data
from api_client import get
from brain import api_keys, availability
from brain.db.session import as_user
from conftest import USER_A, USER_B, connect
from seed import row_id
from test_api_key_screen import ROW, YES, handlers  # noqa: F401  fixtures
from test_api_lists import app, call, make_key  # noqa: F401  fixtures
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures
from test_screens import data_of, edited, send, tap  # noqa: F401  fixtures


@pytest.fixture
def database(fresh_database: str) -> str:
    """The revoke screen is the owner's, and a database has one owner at most."""
    return fresh_database


def get_routes(app) -> set[str]:
    """Every `GET` under `/v1`. `app.routes` does not show the routes of an included router, the schema does."""
    return {path for path, methods in app.openapi()["paths"].items() if path.startswith("/v1") and "get" in methods}


# Each route, and the requests that could give a private thing away: `{side.thing}` is an id of `private_data`.
REQUESTS = {
    "/v1/today": ["today"],
    "/v1/items": [
        "items",
        "items?category_id={hidden.category}",
        "items?project_id={hidden.project}",
        "items?person_id={hidden.person}",
    ],
    "/v1/items/{item_id}": ["items/{shown.item}", "items/{waiting}", "items/{hidden.item}", "items/{held}"],
    "/v1/items/{item_id}/history": ["items/{hidden.item}/history", "items/{held}/history"],
    "/v1/money": ["money"],
    "/v1/money/held": ["money/held"],
    "/v1/categories": ["categories"],
    "/v1/projects": ["projects"],
    "/v1/people": ["people"],
    "/v1/trips/{trip_id}": ["trips/{trip}"],
}


# The routes with no private side, so nothing to prove by asking with and without the right to see it.
PUBLIC_REQUESTS = {
    "/v1/settings": ["settings"],
    "/v1/week": ["week"],
    "/v1/trips": ["trips"],
}


def test_every_read_is_in_the_table(app):
    assert get_routes(app) == set(REQUESTS) | set(PUBLIC_REQUESTS)


@pytest.mark.parametrize("route", REQUESTS)
def test_a_read_gives_nothing_private_to_a_key_that_may_not_see_it(conn, user, call, route):
    data = private_data.make(conn, user, NOW)
    _, held = private_data.add_held(conn, user, NOW, data)
    # A trip over the day both sides are due: every open item is in one of its parts.
    trip = availability.add_trip(conn, user, NOW, NOW.date(), NOW.date()).id
    ids = {"shown": data.shown, "hidden": data.hidden, "waiting": data.waiting, "held": held, "trip": trip}
    private = [
        *map(str, (data.hidden.item, data.hidden.person, data.hidden.project, data.hidden.category, held)),
        "Cita médica",
        "Guardar para Rosa",
        "Rosa",
        "Salud",
        "Cuidado",
        # Its debt, the money kept for it, and the total that counts the debt.
        "30.0000",
        "20.0000",
    ]

    seen = []
    for request in REQUESTS[route]:
        path = request.format(**ids)
        without, with_it = call(path), call(path, see_private=True)

        assert without.status_code in (200, 404), path
        assert [each for each in private if each in without.text] == [], path
        assert with_it.status_code == 200, path
        seen += [each for each in private if each in with_it.text]
    # Else the requests would prove nothing.
    assert seen


def test_each_key_reads_its_own_users_rows_only(app, seeded_database):
    keys, coming = {}, {}
    with connect(seeded_database, "owner") as owner:
        for user_id in (USER_A, USER_B):
            with as_user(owner, user_id):
                keys[user_id] = api_keys.create_in(owner, user_id, NOW, "visa", True)
                coming[user_id] = str(availability.add_trip_in(owner, user_id, NOW, NOW.date(), NOW.date()).id)
    names = ("item", "other item", "category", "project", "person")

    for mine, theirs in ((USER_A, USER_B), (USER_B, USER_A)):
        headers = {"authorization": f"Bearer {keys[mine]}"}
        own = [str(row_id(mine, name)) for name in names] + [coming[mine]]
        foreign = [str(row_id(theirs, name)) for name in names] + [coming[theirs]]
        read = ""
        for route in get_routes(app):
            path = route.replace("{item_id}", own[0]).replace("{trip_id}", coming[mine])
            response = get(app, path, headers=headers)
            assert response.status_code == 200, route
            read += response.text
        assert all(each in read for each in own)
        assert [each for each in foreign if each in read] == []

        item, _, category, project, person, trip = foreign
        for path in (
            f"items/{item}",
            f"items/{item}/history",
            f"items?category_id={category}",
            f"items?project_id={project}",
            f"items?person_id={person}",
            f"trips/{trip}",
        ):
            assert get(app, f"/v1/{path}", headers=headers).status_code == 404, path


def test_a_key_revoked_in_telegram_stops_at_the_next_request(admin, user, call, send, tap):
    admin.execute("UPDATE app_user SET is_owner = true WHERE id = %s", [user])
    assert call("today").status_code == 200
    _, keyboard = send("/ajustes")
    _, keyboard = edited(tap(data_of(keyboard, ROW)))
    _, asking = edited(tap(data_of(keyboard, "Revocar key False")))

    edited(tap(data_of(asking, YES)))

    assert call("today").status_code == 401
