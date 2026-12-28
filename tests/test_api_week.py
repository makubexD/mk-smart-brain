"""spec-api.md section 6: the week."""

import uuid
from datetime import date, time, timedelta
from itertools import count

import pytest

from api_client import get, request
from brain import availability, follow_up_store, schedule
from brain.db.session import as_user
from seed import SEEDS
from test_api_done import assert_answer
from test_api_lists import app, call, make_key  # noqa: F401  fixtures
from test_messages import LIMA, NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures

TODAY = NOW.astimezone(LIMA).date()


def week(call, **params) -> dict:
    response = call("week", **params)
    assert response.status_code == 200, response.json()
    return response.json()


def add_day(conn, user_id, first_day: date, last_day: date | None = None, kind="off") -> str:
    with as_user(conn, user_id):
        return str(availability.add_day_in(conn, user_id, NOW, kind, first_day, last_day, "nota").id)


def holidays(monkeypatch, listed: dict[date, str]) -> None:
    monkeypatch.setattr(follow_up_store, "_holidays", lambda: listed)


def test_the_preset_week_is_answered_with_its_version(call) -> None:
    answered = week(call)

    assert answered["blocks"] == [
        {
            "kind": block.kind,
            "weekdays": list(block.weekdays),
            "starts": f"{block.starts:%H:%M}",
            "ends": f"{block.ends:%H:%M}",
        }
        for block in sorted(schedule.PRESET, key=lambda b: (availability.KINDS.index(b.kind), b.weekdays, b.starts))
    ]
    assert answered["version"] == availability.week_version(schedule.PRESET)
    assert (answered["days"], answered["total"], answered["next_holiday"]) == ([], 0, None)


def test_a_day_that_is_over_is_absent_and_a_note_is_never_shown(call, conn, user) -> None:
    add_day(conn, user, TODAY - timedelta(days=1))
    today = add_day(conn, user, TODAY - timedelta(days=2), TODAY, kind="work")

    answered = week(call)

    assert answered["days"] == [
        {"id": today, "kind": "work", "first_day": (TODAY - timedelta(days=2)).isoformat(), "last_day": str(TODAY)}
    ]
    assert answered["total"] == 1


def test_the_days_are_paged(call, conn, user) -> None:
    ids = [add_day(conn, user, TODAY + timedelta(days=offset)) for offset in (1, 2, 3)]

    answered = week(call, limit=1, offset=1)

    assert [each["id"] for each in answered["days"]] == ids[1:2]
    assert (answered["total"], answered["limit"], answered["offset"]) == (3, 1, 1)


def test_another_users_week_is_not_seen(call, conn, admin, user) -> None:
    other = uuid.uuid4()
    SEEDS["app_user"](admin, other)
    availability.set_blocks(conn, other, NOW, "work", [schedule.Block("work", (6,), time(3), time(4))])
    add_day(conn, other, TODAY)

    answered = week(call)

    assert answered["days"] == []
    assert answered["version"] == availability.week_version(schedule.PRESET)


def test_the_coming_holiday_is_the_next_one_and_its_year_is_not_missing(call, monkeypatch) -> None:
    assert TODAY.year in week(call)["missing_years"]
    coming = TODAY + timedelta(days=1)
    holidays(monkeypatch, {coming: "Feriado"})

    answered = week(call)

    assert answered["next_holiday"] == {"day": coming.isoformat(), "name": "Feriado"}
    assert coming.year not in answered["missing_years"]


def test_a_past_holiday_is_not_the_next_one(call, monkeypatch) -> None:
    holidays(monkeypatch, {TODAY - timedelta(days=1): "Feriado"})

    assert week(call)["next_holiday"] is None


def test_the_week_needs_a_key(app) -> None:
    assert get(app, "/v1/week").status_code == 401


@pytest.fixture
def write(app, make_key, user):
    """One write of the user, with an `Idempotency-Key` of its own unless one is given."""
    authorization = {"authorization": f"Bearer {make_key(user)}"}
    numbers = count()

    def write(method, path, body=None, key=None):
        headers = authorization | {"idempotency-key": key or f"write-{next(numbers)}"}
        return request(app, method, f"/v1/{path}", json=body, headers=headers)

    return write


def read(write) -> dict:
    return write("GET", "week").json()


def of_kind(blocks: list[dict], kind: str) -> list[dict]:
    return [each for each in blocks if each["kind"] == kind]


def hours(weekdays, starts="10:00", ends="11:00") -> dict:
    return {"weekdays": weekdays, "starts": starts, "ends": ends}


def test_the_blocks_replace_their_kind_and_the_others_stay(write) -> None:
    before = read(write)

    response = write("PUT", "week/work", {"version": before["version"], "blocks": [hours([6, 7])]})

    after = read(write)
    assert_answer(response, 200, {"version": after["version"], "blocks": after["blocks"]})
    assert of_kind(after["blocks"], "work") == [{"kind": "work"} | hours([6, 7])]
    for kind in ("sleep", "lunch"):
        assert of_kind(after["blocks"], kind) == of_kind(before["blocks"], kind)
    assert after["version"] != before["version"]


def test_no_blocks_remove_the_kind(write) -> None:
    response = write("PUT", "week/lunch", {"version": read(write)["version"], "blocks": []})

    assert response.status_code == 200, response.json()
    assert of_kind(response.json()["blocks"], "lunch") == []
    assert of_kind(read(write)["blocks"], "work")


def test_a_week_changed_in_telegram_since_it_was_read_stays(write, conn, user) -> None:
    version = read(write)["version"]
    availability.set_blocks(conn, user, NOW, "lunch", [])
    changed = read(write)

    assert_answer(write("PUT", "week/work", {"version": version, "blocks": []}), 409, {"error": "stale"})

    assert read(write) == changed


def test_a_repeated_replacement_answers_as_the_first(write) -> None:
    body = {"version": read(write)["version"], "blocks": [hours([6])]}
    first = write("PUT", "week/work", body, key="once")

    assert_answer(write("PUT", "week/work", body, key="once"), 200, first.json())


@pytest.mark.parametrize(
    "kind, blocks",
    [
        ("work", [hours([1]), hours([1], "12:00", "13:00")]),
        ("work", [hours([1, 1])]),
        ("work", [hours([1])] * 8),
        ("work", [hours([])]),
        ("work", [hours([0])]),
        ("work", [hours([8])]),
        ("work", [hours([True])]),
        ("work", [hours([1], "10:00", "10:00")]),
        ("work", [hours([1], "9:00")]),
        ("work", [hours([1], "0900")]),
        ("work", [hours([1], "24:00")]),
        ("work", [hours([1], "10:00:00")]),
        ("work", [hours([1], "10:00+00:00")]),
        ("work", [hours([1], "10:00\n")]),
        ("work", [hours([1], 900)]),
        ("sleep", [hours([1], "22:00", "12:00"), hours([2], "12:00", "06:00")]),
    ],
    ids=[
        "weekday in two blocks",
        "weekday twice",
        "more blocks than weekdays",
        "no weekday",
        "weekday 0",
        "weekday 8",
        "weekday not a number",
        "equal start and end",
        "one-digit hour",
        "no colon",
        "hour 24",
        "seconds",
        "zone",
        "newline",
        "number",
        "no minute awake",
    ],
)
def test_blocks_that_cannot_be_stored_are_refused(write, kind, blocks) -> None:
    before = read(write)

    response = write("PUT", f"week/{kind}", {"version": before["version"], "blocks": blocks})

    assert_answer(response, 422, {"error": "invalid"})
    assert read(write) == before


def test_an_unknown_kind_is_not_found(write) -> None:
    response = write("PUT", "week/nap", {"version": read(write)["version"], "blocks": []})

    assert_answer(response, 404, {"error": "not_found"})


def days(write) -> list[tuple[str, str, str]]:
    return [(each["kind"], each["first_day"], each["last_day"]) for each in read(write)["days"]]


def later(count_of_days: int) -> str:
    return (TODAY + timedelta(days=count_of_days)).isoformat()


@pytest.mark.parametrize(
    "body, stored",
    [
        ({"kind": "off", "first_day": later(0)}, ("off", later(0), later(0))),
        ({"kind": "work", "first_day": later(-1), "last_day": later(2)}, ("work", later(-1), later(2))),
    ],
    ids=["one day", "range"],
)
def test_days_are_added_and_the_same_again_answers_the_same_id(write, body, stored) -> None:
    first = write("POST", "days-off", body)

    assert first.status_code == 200, first.json()
    assert_answer(write("POST", "days-off", body), 200, first.json())
    assert [each["id"] for each in read(write)["days"]] == [first.json()["id"]]
    assert days(write) == [stored]


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "off", "first_day": later(-1)},
        {"kind": "off", "first_day": later(3), "last_day": later(2)},
        {"kind": "holiday", "first_day": later(1)},
    ],
    ids=["over", "ends before it starts", "another kind"],
)
def test_days_that_cannot_be_stored_are_refused(write, body) -> None:
    assert_answer(write("POST", "days-off", body), 422, {"error": "invalid"})

    assert days(write) == []


def test_a_coming_day_is_removed_and_a_repeat_answers_the_same(write, conn, user) -> None:
    day_id = add_day(conn, user, TODAY)

    for _ in range(2):
        assert_answer(write("DELETE", f"days-off/{day_id}", key="once"), 200, {"id": day_id})

    assert days(write) == []


@pytest.mark.parametrize("which", ["another user's", "unknown", "over"])
def test_a_day_that_is_not_the_users_coming_one_is_not_found(write, conn, admin, user, which) -> None:
    if which == "another user's":
        other = uuid.uuid4()
        SEEDS["app_user"](admin, other)
        day_id = add_day(conn, other, TODAY)
    else:
        day_id = str(uuid.uuid4()) if which == "unknown" else add_day(conn, user, TODAY - timedelta(days=1))
    before = admin.execute("SELECT count(*) FROM day_change").fetchone()

    assert_answer(write("DELETE", f"days-off/{day_id}"), 404, {"error": "not_found"})

    assert admin.execute("SELECT count(*) FROM day_change").fetchone() == before
