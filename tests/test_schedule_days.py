"""Wall-clock intervals and working days (spec-availability.md sections 2 and 3). No database."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from brain.schedule import PRESET, Block, Calendar, DayChange

LIMA, MADRID = ZoneInfo("America/Lima"), ZoneInfo("Europe/Madrid")
CREATED = datetime(2026, 1, 1, tzinfo=UTC)

# A week of March 2026, and an invented holiday on the next Tuesday.
MON, TUE, THU, FRI, SAT, SUN = (date(2026, 3, number) for number in (2, 3, 5, 6, 7, 8))
HOLIDAY = date(2026, 3, 10)

EVERY_DAY, WEEKDAYS = (1, 2, 3, 4, 5, 6, 7), (1, 2, 3, 4, 5)


def calendar(blocks=PRESET, day_changes=(), zone=LIMA):
    return Calendar(zone, tuple(blocks), tuple(day_changes), (), {HOLIDAY: "Invented"})


def at(day, hour, minute=0, zone=LIMA):
    return datetime.combine(day, time(hour, minute), zone)


def change(kind, first_day, last_day=None, order=0, id=0):
    return DayChange(kind, first_day, last_day or first_day, CREATED + timedelta(seconds=order), id)


def block(kind, weekdays, starts, ends):
    return Block(kind, weekdays, time(*starts), time(*ends))


def test_v2_saturday_is_asleep_until_nine():
    assert calendar().is_asleep(at(SAT, 8, 59))
    assert not calendar().is_asleep(at(SAT, 9))


def test_a_block_has_begun_at_its_start():
    assert not calendar().is_asleep(at(FRI, 21, 59))
    assert calendar().is_asleep(at(FRI, 22))


def test_v10_edited_sleep():
    edited = calendar([block("sleep", EVERY_DAY, (23,), (7,))])

    assert not edited.is_asleep(at(SAT, 22, 30))
    assert edited.is_asleep(at(SAT, 23))
    assert edited.is_asleep(at(SUN, 6, 59))
    assert not edited.is_asleep(at(SUN, 7, 30))


def test_v11_the_same_wall_clock_hours_in_another_zone():
    moved = calendar(zone=MADRID)

    assert moved.is_asleep(at(SAT, 8, 59, MADRID))
    assert not moved.is_asleep(at(SAT, 9, zone=MADRID))
    # The same instant, read in each zone.
    assert not moved.is_asleep(at(SAT, 4))
    assert calendar().is_asleep(at(SAT, 4))


def test_an_instant_is_read_in_the_zone_of_the_calendar():
    assert calendar().is_asleep(at(SAT, 8, 59).astimezone(UTC))


def test_a_sleep_belongs_to_the_day_it_starts():
    friday_only = [block("sleep", (5,), (22,), (9,))]

    assert calendar(friday_only).is_asleep(at(SAT, 8, 59))
    assert not calendar(friday_only).is_asleep(at(FRI, 8, 59))


def test_a_sleep_that_ends_the_same_day():
    afternoon = [block("sleep", (6,), (14,), (16,))]

    assert calendar(afternoon).is_asleep(at(SAT, 15))
    assert not calendar(afternoon).is_asleep(at(SAT, 16))
    assert not calendar(afternoon).is_asleep(at(SUN, 15))


def test_a_day_change_on_saturday_moves_no_friday_night():
    night = [block("sleep", (5,), (22,), (9,)), block("work", (5,), (22,), (6,))]

    for kind in ("off", "work"):
        changed = calendar(night, [change(kind, SAT)])
        assert changed.is_asleep(at(SAT, 3))
        assert changed.is_at_work(at(SAT, 3))


def test_a_night_shift_of_a_day_off_is_not_worked():
    night = [block("work", (5,), (22,), (6,))]

    assert not calendar(night, [change("off", FRI)]).is_at_work(at(SAT, 3))


def test_the_preset_week_is_worked_from_monday_to_friday():
    assert [calendar().is_working(day) for day in (MON, TUE, THU, FRI, SAT, SUN)] == [True] * 4 + [False] * 2
    assert calendar().is_at_work(at(FRI, 9))
    assert not calendar().is_at_work(at(FRI, 18))
    assert not calendar().is_at_work(at(SAT, 10))


def test_a_holiday_is_not_a_working_day():
    assert not calendar().is_working(HOLIDAY)
    assert not calendar().is_at_work(at(HOLIDAY, 10))


def test_v5_a_work_change_on_a_holiday_is_a_working_day():
    changed = calendar(day_changes=[change("work", HOLIDAY)])

    assert changed.is_working(HOLIDAY)
    assert changed.is_at_work(at(HOLIDAY, 10))


def test_v7_a_newer_work_day_inside_a_leave():
    changes = [change("work", THU, order=1), change("off", MON, FRI)]
    changed = calendar(day_changes=changes)

    assert [changed.is_working(day) for day in (MON, TUE, THU, FRI)] == [False, False, True, False]


def test_changes_created_at_the_same_instant_are_ordered_by_id():
    changes = [change("work", THU, id=2), change("off", THU, id=1)]

    assert calendar(day_changes=changes).is_working(THU)


def friday_differs(others):
    """Work and lunch on `others`, and shorter ones on Friday."""
    return [
        block("work", others, (9,), (18,)),
        block("lunch", others, (13,), (14,)),
        block("work", (5,), (8,), (15,)),
        block("lunch", (5,), (12,), (13,)),
    ]


@pytest.mark.parametrize(
    "others, day",
    [
        ((1, 2, 3, 4), SAT),
        ((2, 3, 4), MON),  # the Friday of the week before
    ],
)
def test_a_work_day_with_no_block_borrows_the_nearest_earlier_hours(others, day):
    blocks = friday_differs(others)
    changed = calendar(blocks, [change("work", day)])

    assert changed.hours("work", day) == (blocks[2],)
    assert changed.hours("lunch", day) == (blocks[3],)
    assert changed.is_at_work(at(day, 8))
    assert not changed.is_at_work(at(day, 15))


def test_a_day_with_a_work_block_keeps_its_own_hours():
    blocks = friday_differs((1, 2, 3, 4))

    assert calendar(blocks).hours("work", THU) == (blocks[0],)


def test_with_no_work_block_there_are_no_hours():
    changed = calendar([block("lunch", WEEKDAYS, (13,), (14,))], [change("work", SAT)])

    assert changed.is_working(SAT)
    assert changed.hours("work", SAT) == changed.hours("lunch", SAT) == ()


@pytest.mark.parametrize("method", ["is_asleep", "is_at_work"])
def test_a_naive_instant_raises(method):
    with pytest.raises(ValueError, match="time zone"):
        getattr(calendar(), method)(datetime(2026, 3, 7, 9))
