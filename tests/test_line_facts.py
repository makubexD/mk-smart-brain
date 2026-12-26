"""What the buttons of a line need, read from stored rows."""

import uuid
from datetime import date, timedelta

from brain import follow_up, items, ledger, line_facts, states
from brain.channel import Line, Message
from brain.db.session import as_user
from brain.layout import Facts
from brain.line_facts import tick_key
from seed import SEEDS
from test_messages import (  # noqa: F401  `admin` and the like are fixtures
    FRIDAY,
    LATER,
    MON,
    NOW,
    Queue,
    admin,
    at,
    conn,
    create,
    no_holidays,
    queue,
    user,
)  # fmt: skip

TUE = MON + timedelta(days=1)
TODAY_NOON = at(12, day=TUE)


def of_line(item_id: uuid.UUID, outbox_id: uuid.UUID, kind: str = "reminder") -> Message:
    return Message(kind, (Line(item_id, outbox_id, kind, "Foco", "live", None, 1, (), ()),), False)


def read(conn, user_id, message: Message) -> tuple[Facts, int]:
    with as_user(conn, user_id):
        facts, tick_counts = line_facts.facts(conn, user_id, message)
    (item_id,) = facts
    return facts[item_id], tick_counts[item_id]


def daily(conn, user_id) -> uuid.UUID:
    item_id = create(conn, user_id, on=MON)
    follow_up.set_repeat(conn, user_id, item_id, NOW, 1, "day")
    return item_id


def check_row(admin, user_id, day: date = TUE) -> uuid.UUID:
    check, row = uuid.uuid4(), uuid.uuid4()
    admin.execute("INSERT INTO daily_check (id, user_id, day) VALUES (%s, %s, %s)", [check, user_id, day])
    admin.execute(
        "INSERT INTO outbox (id, user_id, daily_check_id, kind, scheduled_for) VALUES (%s, %s, %s, 'check', %s)",
        [row, user_id, check, at(9, day=day)],
    )
    return row


def test_a_new_item_gives_zeros(conn, user, queue):
    item_id = create(conn, user)

    facts, ticks = read(conn, user, of_line(item_id, queue.row(item_id)))

    assert facts == Facts(0, 0, 0, False, False, None, None, None, False)
    assert ticks == 0


def test_the_revision_is_the_snooze_one(conn, admin, user, queue):
    item_id = create(conn, user)
    admin.execute("UPDATE follow_up SET snooze_revision = 3 WHERE item_id = %s", [item_id])

    facts, _ = read(conn, user, of_line(item_id, queue.row(item_id)))

    assert facts.revision == 3


def test_an_undone_done_still_counts(conn, user, queue):
    item_id = create(conn, user)
    row = queue.row(item_id)
    done = states.done(conn, user, item_id, "tg:done:1", LATER)

    facts, _ = read(conn, user, of_line(item_id, row))
    assert (facts.count, facts.completion_id) == (1, done.completion_id)

    states.undo_done(conn, user, item_id, done.completion_id, LATER)
    facts, _ = read(conn, user, of_line(item_id, row))
    assert (facts.count, facts.completion_id) == (1, None)


def test_a_tick_counts_for_ticks_only(conn, user, queue):
    item_id = create(conn, user)
    row = queue.row(item_id)
    done = states.done(conn, user, item_id, tick_key(uuid.uuid4(), item_id, 0), LATER)

    facts, ticks = read(conn, user, of_line(item_id, row))

    assert (facts.count, ticks) == (0, 1)
    assert facts.completion_id == done.completion_id  # the only one that made the row done


def test_the_undo_of_a_reminder_takes_todays_done_before_a_tick(conn, user, queue):
    item_id = daily(conn, user)
    row = queue.row(item_id, scheduled_for=at(11, day=TUE))
    today = states.done(conn, user, item_id, "tg:done:1", TODAY_NOON)
    states.done(conn, user, item_id, tick_key(uuid.uuid4(), item_id, 1), at(13, day=TUE), MON)

    facts, ticks = read(conn, user, of_line(item_id, row))

    assert facts.completion_id == today.completion_id
    assert (facts.count, ticks) == (1, 2)


def test_closing_is_the_same_before_and_after_todays_done(conn, admin, user):
    item_id = daily(conn, user)
    message = of_line(item_id, check_row(admin, user), "check")

    before, _ = read(conn, user, message)
    states.done(conn, user, item_id, "tg:done:1", TODAY_NOON)
    after, _ = read(conn, user, message)

    assert before.closing == after.closing == MON.toordinal()


def test_a_one_off_closes_its_date_or_nothing(conn, admin, user):
    dated = create(conn, user)
    undated = items.create(conn, user, NOW, "Ordenar").item_id
    row = check_row(admin, user)

    assert read(conn, user, of_line(dated, row, "check"))[0].closing == FRIDAY.toordinal()
    assert read(conn, user, of_line(undated, row, "check"))[0].closing == 0


def test_a_repeat_from_done_closes_its_occurrence(conn, admin, user):
    item_id = create(conn, user, on=MON)
    follow_up.set_repeat(conn, user, item_id, NOW, 3, "day", repeat_from="done")

    facts, _ = read(conn, user, of_line(item_id, check_row(admin, user), "check"))

    assert (facts.day, facts.closing) == (MON.toordinal(), MON.toordinal())


def test_ticked_is_of_this_check_and_not_undone(conn, admin, user):
    item_id = daily(conn, user)
    row = check_row(admin, user)
    message = of_line(item_id, row, "check")

    states.done(conn, user, item_id, tick_key(uuid.uuid4(), item_id, 0), TODAY_NOON, MON)
    assert not read(conn, user, message)[0].ticked

    ours = states.done(conn, user, item_id, tick_key(row, item_id, 1), TODAY_NOON)
    assert read(conn, user, message)[0].ticked

    states.undo_done(conn, user, item_id, ours.completion_id, TODAY_NOON)
    assert not read(conn, user, message)[0].ticked


def test_a_tick_that_recorded_the_rest_of_the_money_is_ticked(conn, admin, user):
    item_id = create(conn, user, on=MON)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    ledger.record(conn, user, item_id, NOW, "principal", 50, "first")
    row = check_row(admin, user)

    ledger.done(conn, user, item_id, tick_key(row, item_id, 0), TODAY_NOON, MON, rest="paid")

    facts, ticks = read(conn, user, of_line(item_id, row, "check"))
    assert (facts.ticked, facts.count, ticks) == (True, 0, 1)


def test_a_repeating_item_with_money_is_a_bill(conn, user, queue):
    item_id = create(conn, user)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "month")

    facts, _ = read(conn, user, of_line(item_id, queue.row(item_id)))

    assert (facts.repeats, facts.bill, facts.day) == (True, True, FRIDAY.toordinal())


def test_a_turn_item_gives_its_anchor(conn, admin, user, queue):
    person = uuid.uuid4()
    SEEDS["person"](admin, user)
    admin.execute("INSERT INTO person (id, user_id, name) VALUES (%s, %s, 'Beto')", [person, user])
    item_id = create(conn, user, people=[(person, "with")])
    follow_up.set_turn(conn, user, item_id, NOW, 7, MON)

    facts, _ = read(conn, user, of_line(item_id, queue.row(item_id)))

    assert facts.turn_anchor == MON


def test_another_users_item_is_not_read(conn, admin, user, queue):
    item_id = daily(conn, user)
    states.done(conn, user, item_id, "tg:done:1", LATER)
    other = uuid.uuid4()
    SEEDS["app_user"](admin, other)

    facts, ticks = read(conn, other, of_line(item_id, queue.row(item_id)))

    assert facts == Facts(0, 0, 0, False, False, None, None, None, False)
    assert ticks == 0
