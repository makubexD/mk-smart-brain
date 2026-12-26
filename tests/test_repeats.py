"""Repeat and turn maths (spec-follow-up.md section 6). Pure, with invented dates."""

from datetime import date, timedelta

import pytest

from brain.repeats import MAX_OWED, Repeat, is_users_turn, next_turn_start

# 2 March 2026 is a Monday.
MONDAY, TUESDAY, WEDNESDAY = date(2026, 3, 2), date(2026, 3, 3), date(2026, 3, 4)
DAILY = Repeat(1, "day", None, "date", MONDAY)
BILL = Repeat(1, "month", None, "date", date(2026, 1, 15))
JAN, FEB, MAR = date(2026, 1, 15), date(2026, 2, 15), date(2026, 3, 15)


def test_every_15_days():
    repeat = Repeat(15, "day", None, "date", date(2026, 1, 1))

    assert [repeat.occurrence(n) for n in range(3)] == [date(2026, 1, 1), date(2026, 1, 16), date(2026, 1, 31)]
    assert repeat.slot(date(2026, 1, 30)) == date(2026, 1, 16)
    assert repeat.slot(date(2026, 1, 31)) == date(2026, 1, 31)
    assert repeat.after(date(2026, 1, 16)) == date(2026, 1, 31)


def test_nothing_of_a_series_is_before_its_anchor():
    assert DAILY.slot(date(2026, 3, 1)) is None
    assert DAILY.after(date(2026, 2, 1)) == MONDAY


def test_a_month_keeps_the_anchors_day_or_takes_the_last():
    repeat = Repeat(1, "month", None, "date", date(2026, 1, 31))

    assert [repeat.occurrence(n) for n in (1, 2)] == [date(2026, 2, 28), date(2026, 3, 31)]
    assert repeat.slot(date(2026, 3, 30)) == date(2026, 2, 28)
    assert repeat.after(date(2026, 2, 28)) == date(2026, 3, 31)


def test_29_february_yearly():
    repeat = Repeat(1, "year", None, "date", date(2024, 2, 29))

    assert [repeat.occurrence(n) for n in (1, 4)] == [date(2025, 2, 28), date(2028, 2, 29)]
    assert repeat.slot(date(2025, 2, 27)) == date(2024, 2, 29)


def test_every_2_weeks():
    repeat = Repeat(2, "week", None, "date", MONDAY)

    assert repeat.after(MONDAY) == date(2026, 3, 16)


def test_a_daily_item_missed_monday_and_done_tuesday_closes_tuesday():
    assert DAILY.closed_by(MONDAY, TUESDAY, TUESDAY, set(), False) == TUESDAY
    assert DAILY.next_date(TUESDAY, TUESDAY, {TUESDAY}) == WEDNESDAY


def test_a_done_dated_monday_closes_monday():
    assert DAILY.closed_by(MONDAY, MONDAY, TUESDAY, set(), False) == MONDAY


def test_after_tuesdays_done_one_dated_monday_still_closes_monday():
    assert DAILY.closed_by(WEDNESDAY, MONDAY, TUESDAY, {TUESDAY}, False) == MONDAY
    assert DAILY.next_date(MONDAY, MONDAY, {MONDAY, TUESDAY}) == WEDNESDAY


def test_an_item_already_past_the_slot_takes_its_own_date():
    repeat = Repeat(1, "week", None, "date", MONDAY)
    next_week = date(2026, 3, 9)

    assert repeat.closed_by(next_week, TUESDAY, TUESDAY, {MONDAY}, False) == next_week


def test_a_closed_date_is_passed_over():
    assert DAILY.closed_by(MONDAY, MONDAY, TUESDAY, {MONDAY, TUESDAY}, False) == WEDNESDAY


def test_a_done_before_the_first_date_closes_it():
    assert DAILY.closed_by(date(2026, 3, 1), date(2026, 3, 1), date(2026, 3, 1), set(), False) == MONDAY


@pytest.mark.parametrize("money", [False, True])
def test_a_moved_date_still_closes_its_slot(money):
    repeat = Repeat(1, "month", None, "date", JAN)

    assert repeat.closed_by(date(2026, 1, 18), date(2026, 1, 16), date(2026, 1, 16), set(), money) == JAN


def test_a_bill_unpaid_two_months_pays_the_oldest():
    today = date(2026, 2, 20)

    assert BILL.owed(JAN, today) == [JAN, FEB]
    assert BILL.closed_by(JAN, today, today, set(), True) == JAN
    assert BILL.next_date(JAN, today, {JAN}) == FEB


def test_a_reversed_month_is_owed_alone_and_the_later_one_stays_paid():
    today = date(2026, 2, 20)

    assert BILL.owed(JAN, today, {FEB}) == [JAN]
    assert BILL.closed_by(JAN, today, today, {FEB}, True) == JAN
    assert BILL.next_date(JAN, today, {JAN, FEB}) == MAR


def test_nothing_is_owed_before_the_date():
    assert BILL.owed(MAR, date(2026, 3, 14)) == []


def test_a_done_repeat_counts_from_the_day_done():
    repeat = Repeat(2, "day", None, "done", date(2026, 1, 1))

    assert repeat.next_date(date(2026, 3, 30), date(2026, 3, 22)) == date(2026, 3, 24)
    assert repeat.due_after(date(2026, 3, 22)) is None


def test_2_or_3_days():
    repeat = Repeat(2, "day", 3, "done", MONDAY)

    assert repeat.next_date(MONDAY, MONDAY) == MONDAY + timedelta(days=2)
    assert repeat.due_after(MONDAY) == MONDAY + timedelta(days=3)


def test_a_done_repeat_of_a_month_keeps_the_day_done():
    repeat = Repeat(1, "month", None, "done", MONDAY)

    assert repeat.next_date(MONDAY, date(2026, 1, 31)) == date(2026, 2, 28)


@pytest.mark.parametrize(
    "call",
    [
        lambda repeat: repeat.slot(MONDAY),
        lambda repeat: repeat.owed(MONDAY, MONDAY),
        lambda repeat: repeat.closed_by(MONDAY, MONDAY, MONDAY, set(), False),
    ],
    ids=["slot", "owed", "closed_by"],
)
def test_a_done_repeat_has_no_series(call):
    with pytest.raises(ValueError):
        call(Repeat(1, "day", None, "done", MONDAY))


@pytest.mark.parametrize(
    "days, mine",
    [
        (-15, False),
        (-14, True),
        (-8, True),
        (-7, False),
        (-1, False),
        (0, True),
        (6, True),
        (7, False),
        (13, False),
        (14, True),
    ],
)
def test_weekly_turns_before_and_after_the_anchor(days, mine):
    assert is_users_turn(MONDAY + timedelta(days=days), 7, MONDAY) is mine


@pytest.mark.parametrize("days, start", [(-15, -14), (-14, 0), (-1, 0), (0, 14), (6, 14), (13, 14), (14, 28)])
def test_the_next_turn_starts_after_the_day(days, start):
    assert next_turn_start(MONDAY + timedelta(days=days), 7, MONDAY) == MONDAY + timedelta(days=start)


def test_owed_of_a_very_old_date_is_bounded():
    daily = Repeat(1, "day", None, "date", date(5, 1, 1))

    owed = daily.owed(date(5, 1, 1), date(2026, 3, 2), ())

    assert len(owed) == MAX_OWED + 1
    assert owed[-1] == date(2026, 3, 2)
