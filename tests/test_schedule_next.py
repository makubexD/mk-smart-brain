"""The next allowed, free and waking instants (spec-availability.md section 6). No database."""

from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from brain.schedule import PRESET, Block, Calendar, DayChange, ItemRules, Trip

LIMA, SANTIAGO = ZoneInfo("America/Lima"), ZoneInfo("America/Santiago")
CREATED = datetime(2026, 1, 1, tzinfo=UTC)
MINUTE = timedelta(minutes=1)

# A week of March 2026, and an invented holiday on the next Tuesday.
MON, TUE, WED, THU, FRI, SAT, SUN = (date(2026, 3, number) for number in range(2, 9))
NEXT_MON, HOLIDAY = date(2026, 3, 9), date(2026, 3, 10)
TRIP = UUID(int=1)
EVERY_DAY = (1, 2, 3, 4, 5, 6, 7)


def calendar(blocks=PRESET, day_changes=(), trips=(), zone=LIMA, **settings):
    return Calendar(zone, tuple(blocks), tuple(day_changes), tuple(trips), {HOLIDAY: "Invented"}, **settings)


def at(day, hour, minute=0, zone=LIMA):
    return datetime.combine(day, time(hour, minute), zone)


def block(kind, starts, ends):
    return Block(kind, EVERY_DAY, time(*starts), time(*ends))


def test_the_instant_itself_in_utc():
    found = calendar().next_allowed(ItemRules(), at(TUE, 19), False)

    assert found == at(TUE, 19)
    assert found.tzinfo == UTC


def test_v3_a_work_item_on_a_holiday_waits_a_day():
    wednesday = HOLIDAY + timedelta(days=1)

    assert calendar().next_allowed(ItemRules("work"), at(HOLIDAY, 10), False) == at(wednesday, 9)


def test_v6_a_work_item_waits_for_the_end_of_a_leave():
    leave = calendar(day_changes=[DayChange("off", MON, FRI, CREATED, TRIP)])

    assert leave.next_allowed(ItemRules("work"), at(MON, 10), False) == at(NEXT_MON, 9)


def test_v8_an_office_item_waits_for_lunch():
    assert calendar().next_allowed(ItemRules("office"), at(TUE, 10), False) == at(TUE, 13)


def test_v9_the_nag_after_a_clock_time_waits_for_the_morning():
    on = calendar()

    assert on.next_allowed(ItemRules(), at(SAT, 7), False, clock_time=at(SAT, 7)) == at(SAT, 7)
    assert on.next_allowed(ItemRules(), at(SAT, 7, 30), False) == at(SAT, 9)


def test_v12_the_day_after_the_trip():
    away = calendar(trips=[Trip(TRIP, TUE, THU)])

    assert away.next_allowed(ItemRules("any", needs_home=True), at(TUE, 19), False) == at(FRI, 9)


def test_a_clock_time_to_come_is_the_answer():
    assert calendar().next_allowed(ItemRules(), at(TUE, 18, 30), False, clock_time=at(TUE, 19)) == at(TUE, 19)


def test_a_clock_time_paused_by_a_trip_waits_for_a_free_day():
    away = calendar(trips=[Trip(TRIP, TUE, FRI)])
    item = ItemRules(needs_home=True)

    assert away.next_allowed(item, at(MON, 19), False, clock_time=at(FRI, 23, 30)) == at(SAT, 9)


def test_paused_beyond_the_search_there_is_none():
    away = calendar(trips=[Trip(TRIP, TUE, TUE + timedelta(days=400))])

    assert away.next_allowed(ItemRules(needs_home=True), at(TUE, 10), False) is None


@pytest.mark.parametrize(
    "asked, found",
    [
        (at(TUE, 19), at(WED, 18)),  # free already
        (at(TUE, 10), at(TUE, 18)),
        (at(SAT, 10), at(SUN, 9)),
    ],
)
def test_next_free(asked, found):
    assert calendar().next_free(asked) == found


@pytest.mark.parametrize("personal, found", [(False, at(TUE, 18)), (True, at(TUE, 13))])
def test_next_free_counts_lunch_only_when_it_is_personal(personal, found):
    assert calendar(lunch_is_personal=personal).next_free(at(TUE, 10)) == found


def test_next_free_ignores_trips():
    away = calendar(trips=[Trip(TRIP, TUE, THU)])

    assert away.next_free(at(TUE, 10)) == at(TUE, 18)


@pytest.mark.parametrize(
    "asked, found",
    [
        (at(TUE, 3), at(TUE, 9)),  # asleep: the end of this sleep
        (at(TUE, 9), at(WED, 9)),
        (at(TUE, 15), at(WED, 9)),
    ],
)
def test_next_wake(asked, found):
    assert calendar().next_wake(asked) == found


def test_with_no_blocks_there_is_no_next_start():
    empty = calendar([])

    assert empty.next_free(at(TUE, 10)) is None
    assert empty.next_wake(at(TUE, 10)) is None
    assert empty.next_allowed(ItemRules("work"), at(TUE, 10), False) is None


def test_an_end_in_the_skipped_hour_moves_to_the_first_minute_that_exists():
    # 6 September 2026: the clock goes from 00:00 to 01:00.
    on = calendar([block("sleep", (22, 0), (0, 30))], zone=SANTIAGO)

    assert on.next_wake(at(date(2026, 9, 5), 23, zone=SANTIAGO)) == datetime(2026, 9, 6, 4, tzinfo=UTC)


def test_an_end_in_the_repeated_hour_is_found_both_times():
    # 4 April 2026: 23:00 to 23:59 happens twice.
    on = calendar([block("sleep", (22, 0), (23, 30))], zone=SANTIAGO)
    first = on.next_wake(at(date(2026, 4, 4), 22, zone=SANTIAGO))

    assert first == datetime(2026, 4, 5, 2, 30, tzinfo=UTC)
    assert on.next_wake(first) == first + timedelta(hours=1)


def scan_first(holds, start):
    moment = start
    while not holds(moment):
        moment += MINUTE
    return moment


def scan_next_start(holds, start):
    moment, before = start, holds(start)
    while True:
        moment += MINUTE
        now = holds(moment)
        if now and not before:
            return moment
        before = now


@pytest.mark.parametrize("change", [datetime(2026, 4, 5, 3, tzinfo=UTC), datetime(2026, 9, 6, 4, tzinfo=UTC)])
def test_around_a_clock_change_the_answers_are_those_of_a_scan(change):
    blocks = [block("sleep", (23, 30), (9, 0)), block("work", (10, 0), (18, 0)), block("lunch", (13, 0), (14, 0))]
    on = calendar(blocks, zone=SANTIAGO)
    items = [ItemRules(moment) for moment in ("free", "work", "office", "any")]

    for hours in range(-30, 31, 3):
        start = change + timedelta(hours=hours, minutes=17)
        assert on.next_wake(start) == scan_next_start(lambda moment: not on.is_asleep(moment), start), start
        free = scan_next_start(lambda moment: on.is_allowed(ItemRules(), moment, False), start)
        assert on.next_free(start) == free, start
        for item in items:
            found = scan_first(lambda moment, item=item: on.is_allowed(item, moment, False), start)
            assert on.next_allowed(item, start, False) == found, (start, item.moment)


def test_a_naive_instant_raises():
    for ask in (calendar().next_free, calendar().next_wake):
        with pytest.raises(ValueError, match="time zone"):
            ask(datetime(2026, 3, 3, 7))
    with pytest.raises(ValueError, match="time zone"):
        calendar().next_allowed(ItemRules(), datetime(2026, 3, 3, 7), False)
