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


MONDAY_8, MONDAY_10, MONDAY_19 = at(MON, 8), at(MON, 10), at(MON, 19)


def day(value):
    return Dated(value, value)


def facts(created=MONDAY_8, **fields):
    return Facts(created_at=created, **fields)


def sent(instant, scheduled=None, kind="reminder"):
    return Attempt(scheduled or instant, instant, kind)


def fire(item, now=MONDAY_10):
    found = next_fire(item, CALENDAR, Settings(), now)
    return found and (found.at, found.kind)


def when(item, now=MONDAY_10):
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


@pytest.mark.parametrize(
    ("paused_until", "attempts", "kind"),
    [
        (at(date(2026, 3, 10), 0, 5), (sent(at(MON, 18), kind="turn"),), "reminder"),
        (at(NEXT_TURN, 0, 5), (sent(at(MON, 18), kind="turn"),), "turn"),
    ],
    ids=["the other person's turn", "the first day of the user's own"],
)
def test_an_exact_pause_is_labelled_by_whose_turn_it_is(paused_until, attempts, kind):
    item = weekly_turn(paused_until=paused_until, paused_exact=True, attempts=attempts)

    assert fire(item, at(MON, 19)) == (paused_until, kind)


def test_the_instant_is_in_utc():
    assert when(facts(dates={"on": day(TUE)})).tzinfo == UTC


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


def over_18_days(item):
    """Every message delivered and none answered, from Monday 2 March."""
    now, fires = at(MON, 8), []
    while (found := next_fire(item, CALENDAR, Settings(), now)) and found.at < at(date(2026, 3, 20), 0):
        fires.append((found.at.astimezone(LIMA), found.kind))
        item = replace(item, attempts=(*item.attempts, Attempt(found.at, found.at, found.kind, found.at)))
        now = found.at + timedelta(minutes=1)
    return fires


def march(number, hour):
    return at(date(2026, 3, number), hour)


def clock_repeat(hour, unit="day", first=TUE, **fields):
    return facts(dates={"on": Dated(at=at(first, hour))}, repeat=Repeat(1, unit, None, "date", first), **fields)


@pytest.mark.parametrize("hour", [7, 20])
def test_a_daily_clock_time_is_the_days_message_and_still_asks(hour):
    reminders = [(march(number, hour), "reminder") for number in range(3, 10)]

    assert over_18_days(clock_repeat(hour)) == [*reminders, (march(10, hour), "ask"), (march(17, hour), "ask")]


def test_a_weekly_clock_time_leaves_the_days_between_to_the_pace():
    paced = [(march(n, 18), "reminder") for n in (3, 4, 5, 6)] + [(march(n, 9), "reminder") for n in (7, 8)]

    assert over_18_days(clock_repeat(20, "week", MON)) == [
        (march(2, 20), "reminder"),
        *paced,
        (march(9, 20), "ask"),
        (march(16, 20), "ask"),
    ]


def test_a_daily_clock_time_that_never_gives_up():
    assert over_18_days(clock_repeat(7, on_ignore="never")) == [(march(n, 7), "reminder") for n in range(3, 20)]


def test_an_escalating_clock_time_starts_each_day_at_it():
    fires = over_18_days(clock_repeat(7, on_ignore="escalate"))
    days = {}
    for instant, kind in fires:
        days.setdefault(instant.day, []).append((instant, kind))

    assert [days[n][0] for n in range(3, 10)] == [(march(n, 7), "reminder") for n in range(3, 10)]
    assert [len(days[n]) for n in (3, 4)] == [1, 1]
    assert [instant.hour for instant, _ in days[5]] == [7, 13, 18, 21]  # every 3 hours, where allowed
    assert days[10] == [(march(10, 7), "ask")]


def test_a_paid_bill_waits_for_the_clock_time_of_the_next_month():
    april = date(2026, 4, 1)
    bill = facts(
        dates={"start": Dated(at=at(april, 9)), "due": day(date(2026, 4, 15))},
        money="owe",
        repeat=Repeat(1, "month", None, "date", date(2026, 3, 15)),
        closed=frozenset({date(2026, 3, 15)}),
    )

    assert fire(bill, at(date(2026, 3, 16), 10)) == (at(april, 9), "reminder")


def test_a_clock_time_keeps_its_distance_from_the_due_day():
    item = facts(dates={"on": Dated(at=at(MON, 20)), "due": day(WED)}, repeat=Repeat(1, "week", None, "date", WED))

    fires = [instant for instant, _ in over_18_days(item)]

    assert march(9, 20) in fires
    assert [instant for instant in fires if instant.weekday() == 2 and instant.hour == 20] == []


def test_a_repeats_clock_time_keeps_to_the_users_turns():
    fires = over_18_days(clock_repeat(20, first=MON, turn_days=7, turn_anchor=MON, on_ignore="never"))

    assert [(instant, kind) for instant, kind in fires if 9 <= instant.day <= 16] == [(march(16, 20), "turn")]


@pytest.mark.parametrize("answered", [None, march(3, 20)], ids=["an outage", "a snooze"])
def test_a_repeats_clock_time_adds_nothing_to_a_day_that_had_its_message(answered):
    item = clock_repeat(20, attempts=(sent(march(4, 18)),), last_response_at=answered)

    assert when(item, at(WED, 18, 1)) == march(5, 20)


def test_a_clock_time_moved_later_on_the_day_is_still_sent():
    item = clock_repeat(20, attempts=(sent(march(3, 10)),), last_response_at=march(3, 11))

    assert when(item, march(3, 11)) == march(3, 20)


def test_a_clock_time_comes_back_after_a_long_wait_for_the_question():
    asked = Attempt(march(10, 7), march(10, 7), "ask", march(10, 7))

    found = next_fire(clock_repeat(7, attempts=(asked,)), CALENDAR, Settings(ask_again_days=90), march(10, 8))

    assert (found.at, found.kind) == (at(date(2026, 6, 8), 7), "ask")


def test_an_hourly_pace_stays_replaced_on_a_day_that_had_an_early_message():
    item = clock_repeat(
        20,
        pace_every=1,
        pace_unit="hour",
        on_ignore="never",
        rules=ItemRules("any"),
        attempts=(sent(march(4, 9)),),
        last_response_at=march(3, 21),
    )

    assert when(item, march(4, 9) + timedelta(minutes=1)) == march(4, 20)


def released(done=MONDAY_19, **fields):
    """An undated item whose awaited one was done."""
    return facts(**{"waits_since": at(MON, 8), "awaited_done_at": done, **fields})


@pytest.mark.parametrize(
    ("item", "now", "expected"),
    [
        (released(), at(MON, 19), at(MON, 19)),
        (
            released(waits_since=at(MON, 18, 5), attempts=(sent(at(MON, 18)),), last_response_at=at(MON, 18, 5)),
            at(MON, 19),
            at(MON, 19),
        ),
        (released(done=at(FRI, 23)), at(FRI, 23), at(SAT, 9)),
        (released(urgent=True, waits_since=at(MON, 18, 5), attempts=(sent(at(MON, 18)),)), at(MON, 19), at(MON, 19)),
    ],
    ids=["that evening", "reminded before the wait", "done during sleep", "urgent"],
)
def test_an_undated_item_reminds_when_its_wait_ends(item, now, expected):
    assert when(item, now) == expected


def test_an_undone_wait_is_silent_again():
    assert fire(released(done=None)) is None


def test_after_the_wait_the_pace_goes_on():
    item = released(pace_every=2, pace_unit="day", attempts=(sent(at(MON, 19)),))

    assert when(item, at(MON, 19, 1)) == at(WED, 18)


def test_an_awaited_item_done_again_does_not_break_the_pace():
    item = released(done=at(TUE, 19), attempts=(sent(at(MON, 19)),))

    assert when(item, at(TUE, 19)) == at(date(2026, 3, 9), 18)


def test_a_dated_item_still_follows_its_date_after_a_wait():
    assert when(released(dates={"start": day(WED)}), at(MON, 19)) == at(WED, 18)


def test_an_item_done_since_the_awaited_one_waits_again():
    assert fire(released(done_at=at(MON, 20), attempts=(sent(at(MON, 19)),)), at(MON, 21)) is None


@pytest.mark.parametrize(
    ("closed", "expected"), [(True, at(TUE, 18)), (False, None)], ids=["closed for good", "can be done again"]
)
def test_a_repeating_item_waits_again_only_for_an_item_that_can_be_done_again(closed, expected):
    item = waiting(
        dates={"on": day(TUE)},
        repeat=Repeat(1, "day", None, "date", TUE),
        awaited_done_at=at(MON, 9),
        done_at=at(MON, 10),
        awaited_closed=closed,
    )

    assert when(item, at(MON, 11)) == expected


def test_a_wait_taken_off_reminds_as_any_undated_item():
    assert when(facts(last_response_at=at(MON, 19)), at(MON, 19)) == at(date(2026, 3, 9), 18)


QUIET = Settings(quiet_after_save_minutes=60)


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"dates": {"due": day(MON)}}, at(MON, 20)),
        ({"dates": {"on": day(MON)}}, at(MON, 20)),
        ({"dates": {"start": day(MON)}}, at(MON, 20)),
        ({"dates": {"due": day(WED)}}, at(MON, 20)),
        ({"dates": {"on": day(TUE)}}, at(TUE, 9)),
        ({"pace_every": 1, "pace_unit": "hour"}, at(MON, 20)),
        ({"urgent": True, "dates": {"due": day(MON)}}, at(MON, 19)),
        ({"dates": {"due": Dated(at=at(MON, 19, 30))}}, at(MON, 19, 30)),
        ({"dates": {"start": Dated(at=at(MON, 19, 10))}}, at(MON, 19, 10)),
        ({"dates": {"due": day(MON)}, "created": at(MON, 21, 30)}, at(TUE, 9)),
    ],
)
def test_a_new_item_is_quiet_for_an_hour_unless_urgent_or_a_said_time(fields, expected):
    item = facts(**{"created": MONDAY_19, "rules": ItemRules("any"), **fields})

    assert next_fire(item, CALENDAR, QUIET, item.created_at).at == expected


@pytest.mark.parametrize(
    ("minutes", "paused_until", "expected"),
    [(0, None, at(MON, 19)), (120, at(MON, 19, 30), at(MON, 19, 30)), (60, at(MON, 21), at(MON, 21))],
)
def test_a_snooze_holds_over_the_quiet(minutes, paused_until, expected):
    item = facts(MONDAY_19, dates={"due": day(MON)}, rules=ItemRules("any"), paused_until=paused_until)

    found = next_fire(item, CALENDAR, Settings(quiet_after_save_minutes=minutes), MONDAY_19)

    assert found.at == expected
