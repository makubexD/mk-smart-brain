"""spec-api.md section 6: the trips."""

import uuid
from datetime import date, timedelta
from itertools import count

import pytest

from api_client import get, request
from brain import availability, items, prompts
from brain.db.session import as_user
from seed import SEEDS
from test_api_done import assert_answer
from test_api_lists import app, call, make_key  # noqa: F401  fixtures
from test_messages import LIMA, NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures

TODAY = NOW.astimezone(LIMA).date()


def day(ahead: int) -> date:
    return TODAY + timedelta(days=ahead)


def add_trip(conn, user_id, first_day: date, last_day: date) -> str:
    with as_user(conn, user_id):
        return str(availability.add_trip_in(conn, user_id, NOW, first_day, last_day, "nombre").id)


def add_item(conn, user_id, title, due: date | None = None, **fields) -> str:
    dates = {"due": items.Day(due, due)} if due else None
    return str(items.create(conn, user_id, NOW, title, dates=dates, **fields).item_id)


def answered(call, path, **params) -> dict:
    response = call(path, **params)
    assert response.status_code == 200, response.json()
    return response.json()


def test_the_coming_trips_are_listed_in_order_and_paged(call, conn, user) -> None:
    add_trip(conn, user, day(-5), day(-1))
    later = add_trip(conn, user, day(10), day(12))
    now = add_trip(conn, user, day(-1), day(0))

    assert answered(call, "trips") == {
        "items": [
            {"id": now, "first_day": str(day(-1)), "last_day": str(day(0))},
            {"id": later, "first_day": str(day(10)), "last_day": str(day(12))},
        ],
        "total": 2,
        "limit": 50,
        "offset": 0,
    }
    paged = answered(call, "trips", limit=1, offset=1)
    assert ([each["id"] for each in paged["items"]], paged["total"]) == ([later], 2)


def test_a_review_lists_what_falls_due_then_what_pauses_then_the_rest(call, conn, user) -> None:
    trip_id = add_trip(conn, user, day(1), day(3))
    rest = add_item(conn, user, "Llamar")
    paused = add_item(conn, user, "Regar")
    availability.set_needs_home(conn, user, NOW, uuid.UUID(paused), True)
    due = add_item(conn, user, "Pagar luz", day(2))

    found = answered(call, f"trips/{trip_id}")

    assert found == {
        "id": trip_id,
        "first_day": str(day(1)),
        "last_day": str(day(3)),
        "items": [
            {
                "part": "due_inside",
                "item_id": due,
                "title": "Pagar luz",
                "due": {"first": str(day(2)), "last": str(day(2))},
            },
            {"part": "paused", "item_id": paused, "title": "Regar", "due": None},
            {"part": "continues", "item_id": rest, "title": "Llamar", "due": None},
        ],
        "total": 3,
        "limit": 50,
        "offset": 0,
    }
    paged = answered(call, f"trips/{trip_id}", limit=1, offset=1)
    assert ([each["item_id"] for each in paged["items"]], paged["total"]) == ([paused], 3)


@pytest.mark.parametrize("see_private, count", [(False, 0), (True, 1)])
def test_a_private_item_needs_the_right_to_see_it(call, conn, user, see_private, count) -> None:
    trip_id = add_trip(conn, user, day(1), day(3))
    add_item(conn, user, "Cita", is_private=True)

    found = answered(call, f"trips/{trip_id}", see_private=see_private)

    assert (len(found["items"]), found["total"]) == (count, count)


@pytest.mark.parametrize("which", ["ended", "unknown", "another user's"])
def test_a_trip_that_is_not_the_users_coming_one_is_not_found(call, conn, admin, user, which) -> None:
    if which == "another user's":
        other = uuid.uuid4()
        SEEDS["app_user"](admin, other)
        trip_id = add_trip(conn, other, day(1), day(2))
    else:
        trip_id = str(uuid.uuid4()) if which == "unknown" else add_trip(conn, user, day(-3), day(-1))

    response = call(f"trips/{trip_id}")

    assert (response.status_code, response.json()) == (404, {"error": "not_found"})


@pytest.mark.parametrize("path", ["trips", f"trips/{uuid.UUID(int=0)}"])
def test_the_trips_need_a_key(app, path) -> None:
    assert get(app, f"/v1/{path}").status_code == 401


@pytest.fixture
def write(app, make_key, user):
    """One write of the user, with an `Idempotency-Key` of its own unless one is given."""
    authorization = {"authorization": f"Bearer {make_key(user)}"}
    numbers = count()

    def write(method, path, body=None, key=None):
        headers = authorization | {"idempotency-key": key or f"write-{next(numbers)}"}
        return request(app, method, f"/v1/{path}", json=body, headers=headers)

    return write


def days(first: int, last: int) -> dict[str, str]:
    return {"first_day": str(day(first)), "last_day": str(day(last))}


def listed(write) -> list[dict]:
    return write("GET", "trips").json()["items"]


def test_a_trip_is_added_and_the_same_days_answer_the_same_id(write) -> None:
    first = write("POST", "trips", days(1, 3))

    assert first.status_code == 200, first.json()
    assert_answer(write("POST", "trips", days(1, 3)), 200, first.json())
    assert listed(write) == [first.json() | days(1, 3)]


def test_overlapping_other_days_are_a_second_trip(write) -> None:
    first = write("POST", "trips", days(1, 3)).json()["id"]

    second = write("POST", "trips", days(2, 4)).json()["id"]

    assert [each["id"] for each in listed(write)] == [first, second]


@pytest.mark.parametrize(
    "body",
    [days(-3, -1), days(3, 2), {"first_day": str(day(1))}],
    ids=["over", "ends before it starts", "no last day"],
)
def test_a_trip_that_cannot_be_stored_is_refused(write, body) -> None:
    assert_answer(write("POST", "trips", body), 422, {"error": "invalid"})

    assert listed(write) == []


def test_a_trip_is_moved(write, conn, user) -> None:
    trip_id = add_trip(conn, user, day(1), day(3))

    assert_answer(write("PATCH", f"trips/{trip_id}", days(5, 6)), 200, {"id": trip_id})

    assert listed(write) == [{"id": trip_id} | days(5, 6)]


@pytest.mark.parametrize(
    "body",
    [days(5, 6), days(-3, -1), days(3, 2), {"last_day": str(day(4))}],
    ids=["another trip's days", "over", "ends before it starts", "no first day"],
)
def test_a_trip_that_cannot_be_moved_there_stays(write, conn, user, body) -> None:
    trip_id = add_trip(conn, user, day(1), day(3))
    add_trip(conn, user, day(5), day(6))
    before = listed(write)

    assert_answer(write("PATCH", f"trips/{trip_id}", body), 422, {"error": "invalid"})

    assert listed(write) == before


def test_a_removed_trip_takes_its_open_question_with_it(write, conn, admin, user) -> None:
    trip_id = add_trip(conn, user, day(1), day(3))
    with as_user(conn, user):
        prompts.add_in(conn, user, NOW, "55", "trip_days", trip_id=uuid.UUID(trip_id))

    for _ in range(2):
        assert_answer(write("DELETE", f"trips/{trip_id}", key="once"), 200, {"id": trip_id})

    assert listed(write) == []
    assert admin.execute("SELECT count(*) FROM bot_prompt WHERE user_id = %s", [user]).fetchone() == (0,)


@pytest.mark.parametrize("method, body", [("PATCH", days(5, 6)), ("DELETE", None)], ids=["patch", "delete"])
@pytest.mark.parametrize("which", ["ended", "unknown", "another user's"])
def test_a_change_to_a_trip_that_is_not_the_users_coming_one_is_not_found(
    write, conn, admin, user, which, method, body
) -> None:
    if which == "another user's":
        other = uuid.uuid4()
        SEEDS["app_user"](admin, other)
        trip_id = add_trip(conn, other, day(1), day(2))
    else:
        trip_id = str(uuid.uuid4()) if which == "unknown" else add_trip(conn, user, day(-3), day(-1))
    query = "SELECT id, first_day, last_day FROM trip ORDER BY id"
    before = admin.execute(query).fetchall()

    assert_answer(write(method, f"trips/{trip_id}", body), 404, {"error": "not_found"})

    assert admin.execute(query).fetchall() == before
