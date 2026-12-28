"""spec-api.md section 6: the week."""

import uuid
from datetime import date, time, timedelta

from api_client import get
from brain import availability, follow_up_store, schedule
from brain.db.session import as_user
from seed import SEEDS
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
