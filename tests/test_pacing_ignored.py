"""Ignored reminders: back-off, the question, escalation (spec-follow-up.md sections 4 and 7). Pure, no database."""

from dataclasses import replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from brain.pacing import Attempt, Dated, Facts, Settings, next_fire, skipped
from brain.repeats import Repeat
from brain.schedule import PRESET, Calendar, ItemRules

LIMA = ZoneInfo("America/Lima")
CALENDAR = Calendar(LIMA, PRESET, (), (), {})


def march(number, hour=18, minute=0):
    """2 March 2026 is a Monday. The preset week: sleep 22-9, work Monday to Friday 9-18, lunch 13-14."""
    return datetime.combine(date(2026, 3, 1) + timedelta(days=number - 1), time(hour, minute), LIMA)


def day(number):
    value = march(number).date()
    return Dated(value, value)


def facts(**fields):
    return Facts(created_at=march(2, 8), **fields)


def sent(instant, kind="reminder", delivered=True):
    return Attempt(instant, instant, kind, instant if delivered else None)


def run(item, count, now=None, delivered=True):
    """Sends the next message `count` times. Returns the item with its attempts, and what was sent."""
    now = now or march(2, 10)
    fires = []
    for _ in range(count):
        found = next_fire(item, CALENDAR, Settings(), now)
        fires.append(found)
        item = replace(item, attempts=(*item.attempts, sent(found.at, found.kind, delivered)))
        now = found.at + timedelta(minutes=1)
    return item, fires


def told(fires):
    return [(fire.at, fire.kind) for fire in fires]


def test_n4_the_eighth_day_asks_and_then_weekly():
    _, fires = run(facts(dates={"on": day(2)}), 9)

    first_week = [march(2), march(3), march(4), march(5), march(6), march(7, 9), march(8, 9)]
    assert told(fires) == [(at, "reminder") for at in first_week] + [(march(9), "ask"), (march(16), "ask")]


def test_n5_with_no_delivery_there_is_no_question():
    _, fires = run(facts(dates={"on": day(2)}), 10, delivered=False)

    assert {fire.kind for fire in fires} == {"reminder"}
    assert fires[-1].at == march(11)


def test_never_gives_up_over_thirty_days():
    _, fires = run(facts(dates={"on": day(2)}, on_ignore="never"), 30)

    assert {fire.kind for fire in fires} == {"reminder"}
    assert fires[-1].at.astimezone(LIMA).date() == march(31).date()


def test_an_ask_item_slower_than_daily_keeps_its_pace():
    _, fires = run(facts(dates={"on": day(2)}, pace_every=3, pace_unit="day"), 9)

    assert [fire.at.astimezone(LIMA).day for fire in fires] == [2, 5, 8, 11, 14, 17, 20, 23, 30]
    assert [fire.kind for fire in fires][6:] == ["reminder", "ask", "ask"]


def test_an_hourly_ask_item_is_daily_from_the_second_day():
    _, fires = run(facts(dates={"on": day(2)}, pace_every=1, pace_unit="hour"), 6)

    assert [fire.at for fire in fires] == [march(2, hour) for hour in (18, 19, 20, 21)] + [march(3), march(4)]


def test_a_response_starts_the_count_over():
    item, _ = run(facts(dates={"on": day(2)}), 7)

    _, fires = run(replace(item, last_response_at=march(8, 10)), 1, march(8, 10))

    assert told(fires) == [(march(9), "reminder")]


def test_days_without_a_message_do_not_count():
    _, fires = run(facts(dates={"on": day(2)}, rules=ItemRules("work")), 8)

    assert [fire.kind for fire in fires] == ["reminder"] * 7 + ["ask"]
    assert fires[-1].at == march(11, 9)  # the weekend carried nothing


def test_turn_messages_add_no_ignored_day():
    item = facts(dates={"on": day(2)}, attempts=tuple(sent(march(n), "turn") for n in range(2, 10)))

    _, fires = run(item, 1, march(9, 19))

    assert told(fires) == [(march(10), "reminder")]


def test_n19_daily_again_before_a_due_and_weekly_after_it():
    _, fires = run(facts(dates={"on": day(2), "due": day(20)}), 15)

    assert told(fires)[7:] == [
        (march(9), "ask"),
        (march(16), "ask"),
        *[(march(n), "reminder") for n in (17, 18, 19, 20)],
        (march(23), "ask"),
        (march(30), "ask"),
    ]


def test_after_the_due_day_the_next_question_keeps_its_week():
    _, fires = run(facts(dates={"on": day(2), "due": day(17)}), 14)

    assert told(fires)[7:] == [
        (march(9), "ask"),
        (march(14, 9), "reminder"),
        (march(15, 9), "reminder"),
        (march(16), "reminder"),  # a week after the question, but inside the window
        (march(17), "reminder"),
        (march(18), "ask"),
        (march(25), "ask"),
    ]


@pytest.mark.parametrize(
    "closed, expected",
    [(frozenset(), (march(29, 9), "reminder")), (frozenset({date(2026, 4, 1)}), (march(34), "ask"))],
    ids=["next month open", "next month paid"],
)
def test_a_bill_near_its_next_due_day_is_daily_again(closed, expected):
    monthly = Repeat(1, "month", None, "date", date(2026, 3, 1))
    item = facts(money="owe", dates={"due": day(1)}, repeat=monthly, closed=closed, attempts=(sent(march(27), "ask"),))

    _, fires = run(item, 1, march(28, 10))

    assert told(fires) == [expected]


def test_n20_escalates_from_day_3_also_at_lunch():
    _, fires = run(facts(dates={"on": day(2)}, on_ignore="escalate"), 6)

    # Day 2 keeps the item's own pace, with no back-off.
    assert [fire.at for fire in fires] == [march(2), march(3), march(4, 13), march(4), march(4, 21), march(5, 13)]
    assert [fire.urgent for fire in fires] == [False, False, True, True, True, True]


def test_a_pass_on_the_day_escalation_begins_schedules_nothing_before_it():
    attempts = (sent(march(2)), sent(march(3)))
    item = facts(dates={"on": day(2)}, on_ignore="escalate", attempts=attempts)

    assert next_fire(item, CALENDAR, Settings(), march(4, 13)).at == march(4, 13)


def test_an_answer_days_after_the_question_schedules_nothing_before_it():
    item = facts(dates={"on": day(2)}, last_response_at=march(12, 19), attempts=(sent(march(9), "ask"),))

    assert next_fire(item, CALENDAR, Settings(), march(12, 20)).at == march(12, 19)


def test_n20_asks_on_day_8_is_not_urgent_after_and_keep_starts_over():
    item, fires = run(facts(dates={"on": day(2)}, on_ignore="escalate"), 40)
    asked = next(number for number, fire in enumerate(fires) if fire.kind == "ask")

    assert (fires[asked].at, fires[asked].urgent) == (march(9), False)
    assert {fire.urgent for fire in fires[asked:]} == {False}
    assert (fires[asked + 1].at, fires[asked + 1].kind) == (march(16), "ask")

    kept = replace(item, attempts=item.attempts[: asked + 1], last_response_at=march(9, 19))
    _, after = run(kept, 3, march(9, 19))
    assert [(fire.at, fire.urgent) for fire in after] == [(march(10), False), (march(11), False), (march(12, 13), True)]


def missed(item, scheduled_for, now, calendar=CALENDAR):
    return skipped(item, calendar, Settings(), scheduled_for, now)


HOURLY = facts(pace_every=1, pace_unit="hour", on_ignore="never")


def test_skipped_counts_the_firings_after_the_one_sent():
    assert missed(HOURLY, march(2, 19), march(2, 19, 30)) == 0
    assert missed(HOURLY, march(2, 19), march(2, 21)) == 2


def test_skipped_leaves_out_what_was_not_allowed():
    assert missed(HOURLY, march(2, 21), march(3, 18, 30)) == 1  # only 18:00


def test_skipped_counts_days_of_a_daily_item():
    assert missed(facts(dates={"on": day(2)}), march(2), march(5, 19)) == 3


def test_skipped_stops_at_a_thousand():
    always = Calendar(LIMA, (), (), (), {})

    assert missed(HOURLY, march(2), march(90), always) == 1000


def test_a_turn_item_with_no_pace_skips_nothing():
    assert missed(facts(turn_days=7, turn_anchor=march(2).date()), march(2), march(20)) == 0


def test_an_hour_pace_longer_than_a_day_stays_in_hours():
    item = facts(pace_every=36, pace_unit="hour", on_ignore="never", attempts=(sent(march(2)),))

    _, fires = run(item, 1, march(2, 19))

    assert fires[0].at == march(4)  # 36 hours is 6:00 on the 4th; the first free time after it
