"""Moments, clock times and trip pauses (spec-availability.md sections 3 and 4). No database."""

from datetime import UTC, date, datetime, time
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from brain.schedule import PRESET, Block, Calendar, DayChange, ItemRules, Trip

LIMA = ZoneInfo("America/Lima")
CREATED = datetime(2026, 1, 1, tzinfo=UTC)

# A week of March 2026, and an invented holiday on the next Tuesday.
MON, TUE, WED, THU, FRI, SAT, SUN = (date(2026, 3, number) for number in range(2, 9))
HOLIDAY = date(2026, 3, 10)

WEEKDAYS = (1, 2, 3, 4, 5)
FIRST, SECOND = UUID(int=1), UUID(int=2)


def calendar(blocks=PRESET, day_changes=(), trips=(), **settings):
    return Calendar(LIMA, tuple(blocks), tuple(day_changes), tuple(trips), {HOLIDAY: "Invented"}, **settings)


def at(day, hour, minute=0, second=0):
    return datetime.combine(day, time(hour, minute, second), LIMA)


def change(kind, first_day, last_day=None):
    return DayChange(kind, first_day, last_day or first_day, CREATED, FIRST)


def block(kind, weekdays, starts, ends):
    return Block(kind, weekdays, time(*starts), time(*ends))


def allowed(moment, instant, on=None, urgent=False):
    return (on or calendar()).is_allowed(ItemRules(moment), instant, urgent)


@pytest.mark.parametrize("hour, minute, expected", [(17, 59, False), (18, 0, True), (21, 59, True), (22, 0, False)])
def test_v1_a_free_item_on_a_working_friday(hour, minute, expected):
    assert allowed("free", at(FRI, hour, minute)) is expected


def test_an_empty_moment_is_free():
    assert allowed(None, at(FRI, 18))
    assert not allowed(None, at(FRI, 10))


def test_an_unknown_moment_raises():
    with pytest.raises(ValueError, match="moment"):
        allowed("night", at(FRI, 10))


def test_v3_a_work_item_is_not_allowed_on_a_holiday():
    assert not allowed("work", at(HOLIDAY, 10))


def test_v4_a_free_item_is_allowed_on_a_holiday():
    assert allowed("free", at(HOLIDAY, 11))


def test_v5_offices_stay_closed_on_a_holiday_that_is_worked():
    worked = calendar(day_changes=[change("work", HOLIDAY)])

    assert allowed("work", at(HOLIDAY, 10), worked)
    assert not allowed("office", at(HOLIDAY, 13), worked)
    assert not allowed("office", at(HOLIDAY, 10), worked)


def test_an_office_block_past_midnight_stays_closed_after_a_weekend_or_holiday() -> None:
    night = calendar([block("work", WEEKDAYS, (22,), (6,)), block("lunch", WEEKDAYS, (1,), (2,))])

    assert allowed("office", at(TUE, 1, 30), night)
    assert not allowed("office", at(MON, 3, 30), night)  # the night of a Sunday
    assert not allowed("office", at(date(2026, 3, 11), 3, 30), night)  # the night of the holiday


def test_v6_no_work_reminders_on_leave():
    leave = calendar(day_changes=[change("off", MON, FRI)])

    assert not any(allowed("work", at(day, 10), leave) for day in (MON, TUE, WED, THU, FRI))


@pytest.mark.parametrize("hour, expected", [(10, False), (13, True), (14, False)])
def test_v8_an_office_item_on_a_working_day(hour, expected):
    assert allowed("office", at(TUE, hour)) is expected


@pytest.mark.parametrize("urgent, expected", [(True, True), (False, False)])
def test_v17_a_free_item_at_lunch(urgent, expected):
    assert allowed("free", at(TUE, 13), urgent=urgent) is expected


@pytest.mark.parametrize("urgent", [True, False])
def test_v18_lunch_is_personal(urgent):
    personal = calendar(lunch_is_personal=True, urgent_at_lunch=False)

    assert allowed("free", at(TUE, 13), personal, urgent=urgent)


def test_urgent_at_lunch_off():
    assert not allowed("free", at(TUE, 13), calendar(urgent_at_lunch=False), urgent=True)


def test_lunch_outside_the_work_block_counts_on_working_days_only():
    late = calendar([block("work", WEEKDAYS, (9,), (13,)), block("lunch", WEEKDAYS, (13,), (14,))])

    assert not allowed("free", at(TUE, 13), late)
    assert allowed("free", at(SAT, 13), late)


def test_a_work_item_is_allowed_at_lunch():
    assert allowed("work", at(TUE, 13))


@pytest.mark.parametrize("day, expected", [(TUE, True), (SAT, False)])
def test_work_only_on_working_days(day, expected):
    assert allowed("work", at(day, 10)) is expected


def test_any_is_allowed_awake_and_not_asleep():
    assert allowed("any", at(TUE, 10))
    assert allowed("any", at(SAT, 10))
    assert not allowed("any", at(TUE, 23))


@pytest.mark.parametrize("moment", [None, "work", "office", "any"])
def test_sleep_wins_over_every_moment(moment):
    blocks = [block("sleep", WEEKDAYS, (12,), (14,)), *PRESET[1:]]

    assert not allowed(moment, at(TUE, 13), calendar(blocks), urgent=True)


@pytest.mark.parametrize("hour, expected", [(10, True), (13, True), (19, False)])
def test_office_on_a_weekday_off_uses_the_work_hours(hour, expected):
    assert allowed("office", at(TUE, hour), calendar(day_changes=[change("off", TUE)])) is expected


def test_office_on_a_weekday_with_no_work_block_uses_the_earlier_hours():
    blocks = [block("work", (1, 2, 3, 4), (10,), (16,)), block("lunch", (1, 2, 3, 4), (13,), (14,))]

    assert allowed("office", at(FRI, 10), calendar(blocks))
    assert not allowed("office", at(FRI, 9), calendar(blocks))


def test_office_is_never_allowed_on_a_worked_saturday():
    worked = calendar(day_changes=[change("work", SAT)])

    assert allowed("work", at(SAT, 10), worked)
    assert not allowed("office", at(SAT, 13), worked)


def test_office_with_no_lunch_block_uses_the_work_block():
    assert allowed("office", at(TUE, 10), calendar(PRESET[:2]))


def test_with_no_work_block():
    empty = calendar(PRESET[:1], [change("work", TUE)])

    assert not allowed("office", at(TUE, 10), empty)
    assert not allowed("work", at(TUE, 10), empty)
    assert allowed("free", at(TUE, 10), empty)


def test_v9_a_clock_time_in_sleep():
    on = calendar()

    assert on.is_allowed(ItemRules(), at(TUE, 7), False, clock_time=at(TUE, 7))
    assert not on.is_allowed(ItemRules(), at(TUE, 7, 30), False)


@pytest.mark.parametrize(
    "instant, expected",
    [
        (at(TUE, 7, 0, 20), True),
        (at(TUE, 7, 59, 59), True),
        (at(TUE, 8), False),
        (at(TUE, 9), False),  # two hours late, at work
        (at(TUE, 6, 59, 59), False),
    ],
)
def test_how_late_a_clock_time_counts(instant, expected):
    assert calendar().is_allowed(ItemRules(), instant, False, clock_time=at(TUE, 7)) is expected


def test_a_clock_time_still_to_come_changes_nothing():
    assert calendar().is_allowed(ItemRules(), at(TUE, 19), False, clock_time=at(TUE, 20))
    assert not calendar().is_allowed(ItemRules(), at(TUE, 10), False, clock_time=at(TUE, 20))


def test_the_grace_counts_the_time_that_passed_across_a_clock_change():
    zone = ZoneInfo("America/Santiago")  # 4 April 2026: 23:00 to 23:59 happens twice
    on = Calendar(zone, (block("sleep", (6,), (22,), (9,)),), (), (), {})
    first = datetime(2026, 4, 4, 23, 30, tzinfo=zone)
    again = first.replace(fold=1)

    assert not on.is_allowed(ItemRules(), again, False, clock_time=first)
    assert on.is_allowed(ItemRules(), again, False, clock_time=again)


def test_v12_a_trip_pauses_an_item_that_needs_home():
    away = calendar(trips=[Trip(FIRST, TUE, THU)])
    item = ItemRules(needs_home=True)

    assert not any(away.is_allowed(item, at(day, 19), False) for day in (TUE, WED, THU))
    assert away.is_allowed(item, at(MON, 19), False)
    assert away.is_allowed(item, at(FRI, 19), False)


@pytest.mark.parametrize("needs_home", [None, False])
def test_a_trip_does_not_pause_an_item_that_does_not_need_home(needs_home):
    away = calendar(trips=[Trip(FIRST, TUE, THU)])

    assert away.is_allowed(ItemRules(needs_home=needs_home), at(WED, 19), False)


def test_v13_an_item_with_no_record_due_inside_the_trip():
    away = calendar(trips=[Trip(FIRST, TUE, THU)])

    assert away.is_allowed(ItemRules(due=(WED, WED)), at(WED, 19), False)


@pytest.mark.parametrize("due", [(MON, MON), (FRI, FRI), (WED, SAT)])
def test_an_item_with_a_due_is_not_paused_without_its_confirmation(due):
    away = calendar(trips=[Trip(FIRST, TUE, THU)])

    assert away.is_allowed(ItemRules(needs_home=True, due=due), at(WED, 19), False)


@pytest.mark.parametrize(
    "confirmed_trip_id, confirmed_due, expected",
    [(FIRST, SAT, False), (SECOND, SAT, True), (FIRST, FRI, True)],
)
def test_a_confirmation_counts_for_its_trip_and_due_day(confirmed_trip_id, confirmed_due, expected):
    away = calendar(trips=[Trip(FIRST, TUE, THU)])
    item = ItemRules(needs_home=True, due=(WED, SAT), confirmed_trip_id=confirmed_trip_id, confirmed_due=confirmed_due)

    assert away.is_allowed(item, at(WED, 19), False) is expected


def test_a_trip_pause_wins_over_a_clock_time():
    away = calendar(trips=[Trip(FIRST, TUE, THU)])

    assert not away.is_allowed(ItemRules(needs_home=True), at(WED, 19), False, clock_time=at(WED, 19))


def test_a_clock_time_paused_by_a_trip_gets_no_grace_after_midnight():
    away = calendar(trips=[Trip(FIRST, TUE, THU)])
    item, asked = ItemRules(needs_home=True), at(THU, 23, 30)

    assert not away.is_allowed(item, at(FRI, 0), False, clock_time=asked)


def test_the_grace_does_not_reach_into_a_trip():
    away = calendar(trips=[Trip(FIRST, WED, THU)])

    assert not away.is_allowed(ItemRules(needs_home=True), at(WED, 0), False, clock_time=at(TUE, 23, 30))


@pytest.mark.parametrize(
    "instant, clock_time",
    [(datetime(2026, 3, 3, 7), at(TUE, 7)), (at(TUE, 7), datetime(2026, 3, 3, 7))],
)
def test_a_naive_time_raises(instant, clock_time):
    with pytest.raises(ValueError, match="time zone"):
        calendar().is_allowed(ItemRules(), instant, False, clock_time=clock_time)
