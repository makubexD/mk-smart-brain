from datetime import date, time

import pytest
from psycopg import Connection

from brain import availability, capture
from brain.calendar_store import load_calendar_in
from brain.db.session import as_user
from conftest import USER_A
from test_capture_confirm import confirm, part_of
from test_capture_create import AT, app, count, send, stored  # noqa: F401  `app` is a fixture


def calendar(conn: Connection):
    with as_user(conn, USER_A):
        return load_calendar_in(conn, USER_A, AT, {})


def days_off(conn: Connection) -> list[tuple[date, date]]:
    return [(change.first_day, change.last_day) for change in calendar(conn).day_changes]


def work_hours(conn: Connection) -> list[tuple]:
    return [(block.weekdays, block.starts, block.ends) for block in calendar(conn).blocks if block.kind == "work"]


def only_part(result: capture.Proposed) -> tuple[str, str, dict]:
    [part] = result.parts
    return part.kind, part.status, part.value


def test_today_off_is_added_once_and_can_be_removed(app: Connection) -> None:
    result = send(app, "hoy no trabajo")

    assert send(app, "hoy no trabajo") == result
    assert only_part(result)[:2] == ("day_off", "applied")
    assert days_off(app) == [(date(2026, 12, 22), date(2026, 12, 22))]
    assert count(app, "item") == 0

    assert capture.remove_part(app, USER_A, part_of(result, "day_off"), AT).status == "removed"
    assert days_off(app) == []


def test_a_day_already_off_offers_no_removal(app: Connection) -> None:
    availability.add_day(app, USER_A, AT, "off", date(2026, 12, 22))

    result = send(app, "hoy no trabajo")

    assert "id" not in only_part(result)[2]
    assert capture.remove_part(app, USER_A, part_of(result, "day_off"), AT).status == "applied"
    assert len(days_off(app)) == 1


def test_vacations_are_offered_then_added(app: Connection) -> None:
    result = send(app, "vacaciones del 3 al 7")

    assert only_part(result) == ("day_off", "offered", {"first": "2027-01-03", "last": "2027-01-07"})
    assert days_off(app) == []
    assert confirm(app, part_of(result, "day_off")) == "confirmed"
    assert days_off(app) == [(date(2027, 1, 3), date(2027, 1, 7))]


def test_vacations_this_week_are_offered(app: Connection) -> None:
    result = send(app, "vacaciones esta semana")

    assert only_part(result) == ("day_off", "offered", {"first": "2026-12-22", "last": "2026-12-27"})


@pytest.mark.parametrize(
    ("message", "starts", "ends"),
    [
        ("ahora trabajo de 8 a 5", time(8), time(17)),
        ("Ahora trabajo de 10 a 7.", time(10), time(19)),
        ("ahora trabajo de 8:30 a 17:00", time(8, 30), time(17)),
        ("ahora trabajo de 22 a 6", time(22), time(6)),
    ],
)
def test_new_hours_are_offered_on_the_days_worked(app: Connection, message: str, starts: time, ends: time) -> None:
    before = work_hours(app)

    result = send(app, message)

    assert only_part(result)[:2] == ("week", "offered")
    assert work_hours(app) == before
    confirm(app, part_of(result, "week"))
    assert work_hours(app) == [((1, 2, 3, 4, 5), starts, ends)]


def test_a_city_proposes_its_zone(app: Connection) -> None:
    result = send(app, "estoy en Madrid")

    assert only_part(result) == ("timezone", "offered", {"zone": "Europe/Madrid"})
    assert calendar(app).zone.key == "America/Lima"
    assert count(app, "item") == 0
    confirm(app, part_of(result, "timezone"))
    assert calendar(app).zone.key == "Europe/Madrid"


@pytest.mark.parametrize(
    "message",
    [
        "estoy en la oficina",
        "estoy en reunión",
        "cuando estoy en Madrid llamar a Rosa",
        "comprar pasajes para las vacaciones del 3 al 7",
        "avisar a Ana que hoy no trabajo",
        "vacaciones con Ana",
    ],
)
def test_other_words_are_an_item_with_no_day_off(app: Connection, message: str) -> None:
    result = send(app, message)

    assert isinstance(result, capture.Captured) and result.new
    assert days_off(app) == []


P5 = "el 31 viajo, recuérdame 5 días antes que Ana me debe devolver la maleta"


@pytest.mark.parametrize("message", ["viajo el 31", P5])
def test_a_trip_is_offered_on_the_item_and_added_with_the_return(app: Connection, message: str) -> None:
    result = send(app, message)

    assert stored(app, result.item_id)["dates"]["on"] == "12-31"
    part_id = part_of(result, "trip")
    for choice in (None, "2026-12-30", "no"):
        with pytest.raises(ValueError):
            confirm(app, part_id, choice)
    assert calendar(app).trips == ()

    assert confirm(app, part_id, date(2027, 1, 4)) == "confirmed"
    assert [(trip.first_day, trip.last_day) for trip in calendar(app).trips] == [(date(2026, 12, 31), date(2027, 1, 4))]


def test_a_swapped_start_leaves_the_due_of_a_plain_repeat(app: Connection) -> None:
    result = send(app, "informe cada semana desde el 4 de enero a las 8 antes del 8 de enero a las 8")
    [start] = [part for part in result.parts if part.kind == "date" and part.value["role"] == "start"]
    before = stored(app, result.item_id)["dates"]

    confirm(app, start.id)

    after = stored(app, result.item_id)["dates"]
    assert after["start"] != before["start"]
    assert after["due"] == before["due"]
