"""First reminder, pace, turns, waiting and snooze (spec-follow-up.md sections 3, 5 and 6). Pure, no database."""

from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from brain.pacing import Attempt, Dated, Facts, Settings, next_fire
from brain.repeats import Repeat
from brain.schedule import PRESET, Calendar, ItemRules

LIMA = ZoneInfo("America/Lima")
# 2 March 2026 is a Monday. The preset week: sleep 22-9, work Monday to Friday 9-18, lunch 13-14.
MON, TUE, WED, THU, FRI, SAT = (date(2026, 3, number) for number in range(2, 8))
CALENDAR = Calendar(LIMA, PRESET, (), (), {})


def at(day, hour, minute=0, second=0):
    return datetime.combine(day, time(hour, minute, second), LIMA)


def day(value):
    return Dated(value, value)


def facts(created=at(MON, 8), **fields):
    return Facts(created_at=created, **fields)


def sent(instant, scheduled=None, kind="reminder"):
    return Attempt(scheduled or instant, instant, kind)


def fire(item, now=at(MON, 10)):
    found = next_fire(item, CALENDAR, Settings(), now)
    return found and (found.at, found.kind)


def when(item, now=at(MON, 10)):
    found = fire(item, now)
    return found and found[0]


def test_n1_a_free_item_starting_on_a_working_day_fires_at_18_once_a_day():
    item = facts(dates={"start": day(TUE)})

    assert fire(item) == (at(TUE, 18), "reminder")
    assert when(replace(item, attempts=(sent(at(TUE, 18)),)), at(TUE, 18, 1)) == at(WED, 18)


def test_n2_an_hourly_item_is_silent_in_sleep():
    item = facts(pace_every=1, pace_unit="hour", on_ignore="never", attempts=(sent(at(MON, 21, 30)),))

    assert when(item, at(MON, 21, 31)) == at(TUE, 18)  # free, so not at work


def test_n2_an_hourly_any_item_goes_at_the_end_of_sleep():
    item = facts(pace_every=1, pace_unit="hour", rules=ItemRules("any"), attempts=(sent(at(MON, 21, 30)),))

    assert when(item, at(MON, 21, 31)) == at(TUE, 9)


def test_an_hourly_pace_keeps_its_minute():
    item = facts(pace_every=2, pace_unit="hour", attempts=(sent(at(MON, 18, 0, 20), scheduled=at(MON, 18)),))

    assert when(item, at(MON, 18, 1)) == at(MON, 20)


def test_missed_hours_are_one_message_due_now():
    item = facts(pace_every=1, pace_unit="hour", attempts=(sent(at(MON, 18)),))

    assert when(item, at(MON, 21)) == at(MON, 19)
    assert when(item, at(MON, 23)) == at(TUE, 18)


def test_n3_a_clock_time_in_sleep_fires_then():
    item = facts(dates={"on": Dated(at=at(TUE, 7))})

    assert when(item) == at(TUE, 7)
    assert when(item, at(TUE, 7, 30)) == at(TUE, 7)
    assert when(item, at(TUE, 8, 30)) == at(TUE, 18)  # an hour late, it waits like any other


def test_a_clock_time_is_one_message():
    item = facts(dates={"on": Dated(at=at(TUE, 7))}, attempts=(sent(at(TUE, 7)),))

    assert when(item, at(TUE, 7, 1)) == at(WED, 18)


@pytest.mark.parametrize(
    "dates, expected",
    [
        ({"start": day(WED)}, at(WED, 18)),
        ({"on": day(WED)}, at(WED, 18)),
        ({"start": day(TUE), "on": day(WED)}, at(TUE, 18)),
        ({"start": day(TUE), "due": day(FRI)}, at(TUE, 18)),
        ({"due": day(FRI)}, at(TUE, 18)),
        ({"due": day(TUE)}, at(MON, 18)),  # its lead is past
        ({"start": Dated(WED, date(2026, 3, 31))}, at(WED, 18)),  # a range starts on its first day
        ({"start": day(TUE), "on": Dated(at=at(WED, 7))}, at(WED, 7)),
    ],
    ids=["start", "on", "start over on", "start with due", "due", "due soon", "a range", "a clock time on a start"],
)
def test_the_first_reminder(dates, expected):
    assert when(facts(dates=dates)) == expected


def test_no_date_and_urgent_goes_at_the_next_allowed_instant():
    assert when(facts(urgent=True)) == at(MON, 13)  # urgent reaches lunch


def test_no_date_and_not_urgent_waits_a_week_and_repeats_weekly():
    item = facts()

    assert when(item) == at(date(2026, 3, 9), 18)
    again = replace(item, attempts=(sent(at(date(2026, 3, 9), 18)),))
    assert when(again, at(date(2026, 3, 10), 10)) == at(date(2026, 3, 16), 18)


@pytest.mark.parametrize("money", ["held", "advance"])
def test_money_kept_with_no_date_never_reminds(money):
    assert fire(facts(money=money, urgent=True, pace_every=1, pace_unit="day")) is None
    assert when(facts(money=money, dates={"on": day(WED)})) == at(WED, 18)


def test_it_goes_on_past_the_due_day():
    item = facts(dates={"due": day(MON)}, attempts=(sent(at(FRI, 18)),))

    assert when(item, at(FRI, 19)) == at(SAT, 9)


@pytest.mark.parametrize("state", ["done", "dropped"])
def test_a_closed_item_sends_nothing(state):
    assert fire(facts(state=state, dates={"on": day(TUE)})) is None


def test_a_due_with_a_clock_time_reminds_before_it_and_at_it():
    item = facts(dates={"due": Dated(at=at(FRI, 11))})

    assert when(item) == at(TUE, 18)
    before = replace(item, attempts=(sent(at(THU, 18)),))
    assert when(before, at(THU, 19)) == at(FRI, 11)
    after = replace(item, attempts=(sent(at(FRI, 11)),))
    assert when(after, at(FRI, 11, 1)) == at(SAT, 9)


def weekly_turn(**fields):
    return facts(turn_days=7, turn_anchor=MON, **fields)


NEXT_TURN = date(2026, 3, 16)


def test_n11_one_turn_message_a_turn():
    item = weekly_turn()

    assert fire(item) == (at(MON, 18), "turn")
    told = replace(item, attempts=(sent(at(MON, 18), kind="turn"),))
    assert fire(told, at(MON, 19)) == (at(NEXT_TURN, 18), "turn")


def test_n11_silent_in_the_other_persons_week():
    item = weekly_turn(created=at(date(2026, 3, 9), 8))

    assert fire(item, at(date(2026, 3, 10), 10)) == (at(NEXT_TURN, 18), "turn")


def test_a_pace_adds_reminders_in_the_users_turn_only():
    item = weekly_turn(pace_every=1, pace_unit="day", attempts=(sent(at(MON, 18), kind="turn"),))

    assert fire(item, at(MON, 19)) == (at(TUE, 18), "reminder")
    last = replace(item, attempts=(sent(at(date(2026, 3, 8), 9)),))  # the Sunday that ends the turn
    assert fire(last, at(date(2026, 3, 8), 10)) == (at(NEXT_TURN, 18), "turn")


def test_a_clock_time_is_sent_in_the_other_persons_turn():
    item = weekly_turn(dates={"on": Dated(at=at(date(2026, 3, 10), 7))})

    assert when(item) == at(date(2026, 3, 10), 7)


def waiting(**fields):
    return facts(waits_since=at(MON, 8), **fields)


def test_n12_silent_until_the_awaited_item_is_done_and_again_when_undone():
    item = waiting(dates={"on": day(TUE)})

    assert fire(item) is None
    released = replace(item, awaited_done_at=at(WED, 10))
    assert when(released, at(WED, 10, 1)) == at(WED, 18)
    assert fire(replace(released, awaited_done_at=None)) is None


@pytest.mark.parametrize(
    "awaited, done",
    [(at(MON, 7), None), (at(MON, 9), at(MON, 9, 30))],
    ids=["before the wait", "before its own done"],
)
def test_an_old_completion_of_the_awaited_item_frees_nothing(awaited, done):
    assert fire(waiting(dates={"on": day(TUE)}, awaited_done_at=awaited, done_at=done)) is None


def test_a_waiting_item_reminds_near_its_deadline():
    assert when(waiting(dates={"due": day(date(2026, 3, 13))})) == at(date(2026, 3, 10), 18)


def test_snoozed_an_hour_on_a_daily_item():
    until = at(MON, 19, 0)
    item = facts(dates={"on": day(MON)}, paused_until=until, attempts=(sent(at(MON, 18)),))

    assert when(item, at(MON, 18, 0, 30)) == until
    assert when(item, until + timedelta(seconds=20)) == until
    told = replace(item, attempts=(*item.attempts, sent(until + timedelta(seconds=20))))
    assert when(told, at(MON, 19, 1)) == at(TUE, 18)


def test_a_snooze_wins_over_a_later_pace():
    item = facts(pace_every=7, pace_unit="day", paused_until=at(TUE, 19), attempts=(sent(at(MON, 18)),))

    assert when(item, at(MON, 18, 1)) == at(TUE, 19)


def test_a_date_moved_past_the_snooze_wins():
    item = facts(dates={"on": day(FRI)}, paused_until=at(TUE, 19))

    assert when(item) == at(FRI, 18)


def test_snoozed_and_waiting_stays_silent():
    assert fire(waiting(dates={"on": day(MON)}, paused_until=at(TUE, 19))) is None


def test_snoozed_into_the_other_persons_turn_waits_for_the_users():
    item = weekly_turn(paused_until=at(date(2026, 3, 10), 19), attempts=(sent(at(MON, 18), kind="turn"),))

    assert fire(item, at(MON, 19)) == (at(NEXT_TURN, 18), "turn")


def test_the_instant_is_in_utc():
    assert when(facts(dates={"on": day(TUE)})).tzinfo == UTC


def test_a_missed_repeat_with_a_clock_time_keeps_it_on_the_next_occurrence():
    daily = facts(
        dates={"on": Dated(at=at(TUE, 7))},
        repeat=Repeat(1, "day", None, "date", TUE),
        attempts=(sent(at(TUE, 7)),),
    )

    assert when(daily, at(TUE, 7, 1)) == at(WED, 7)

    missed = replace(daily, attempts=(sent(at(TUE, 7)), sent(at(WED, 7))))

    assert when(missed, at(WED, 7, 1)) == at(THU, 7)

    next_monday = date(2026, 3, 9)
    weekly = facts(
        dates={"on": Dated(at=at(MON, 20))},
        repeat=Repeat(1, "week", None, "date", MON),
        attempts=(sent(at(MON, 20)), sent(at(next_monday, 18))),
    )
    assert when(weekly, at(next_monday, 18, 1)) == at(next_monday, 20)


def test_a_date_moved_later_is_not_overshot_by_a_slow_pace():
    item = facts(
        dates={"on": day(THU)},
        pace_every=7,
        pace_unit="day",
        attempts=(sent(at(TUE, 18)),),
        last_response_at=at(TUE, 19),  # the change of the date
    )

    assert when(item, at(TUE, 19)) == at(THU, 18)


def test_a_moved_bill_is_due_on_its_new_date():
    bill = facts(
        dates={"start": day(MON), "due": day(date(2026, 3, 23))},
        money="owe",
        repeat=Repeat(1, "month", None, "date", date(2026, 3, 15)),
        attempts=(Attempt(at(date(2026, 3, 17), 18), at(date(2026, 3, 17), 18), "ask", at(date(2026, 3, 17), 18)),),
    )

    assert when(bill, at(date(2026, 3, 17), 19)) == at(date(2026, 3, 20), 18)


def test_an_item_never_reminded_is_not_late_for_the_time_before_an_edit():
    item = facts(urgent=True, last_response_at=at(FRI, 19))

    assert when(item, at(FRI, 19)) == at(FRI, 19)
