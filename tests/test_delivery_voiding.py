"""Every change that ends or holds back an item's messages voids and marks them (spec-delivery.md section 3)."""

import uuid
from datetime import date, datetime, time, timedelta
from itertools import count
from zoneinfo import ZoneInfo

import psycopg
import pytest

from brain import availability, delivery, follow_up, follow_up_store, items, ledger, messages, states, ticker
from brain.clock import FixedClock
from brain.db.session import as_user
from conftest import connect
from fake_channel import FakeChannel
from seed import SEEDS

LIMA = ZoneInfo("America/Lima")
# Monday 2 March 2026.
MON, FRIDAY = date(2026, 3, 2), date(2026, 3, 6)


def at(hour: int) -> datetime:
    return datetime.combine(MON, time(hour), LIMA)


NOW, THEN, LATER = at(10), at(11), at(12)


@pytest.fixture(autouse=True)
def no_holidays(monkeypatch):
    monkeypatch.setattr(follow_up_store, "_holidays", lambda: {})


@pytest.fixture
def admin(database):
    with psycopg.connect(database, autocommit=True) as conn:
        yield conn


@pytest.fixture
def conn(database):
    with connect(database, "app") as conn:
        yield conn


@pytest.fixture
def user(admin, conn):
    user_id = uuid.uuid4()
    SEEDS["app_user"](admin, user_id)
    with as_user(conn, user_id):
        availability.seed_week_in(conn, user_id, NOW)
    return user_id


class Outbox:
    def __init__(self, admin, user_id):
        self.admin, self.user_id = admin, user_id
        self._days = count()

    def queue(self, item_id):
        """A sent row of the item and a pending one, newer than any queued before."""
        rows = []
        for status in ("sent", "pending"):
            number = next(self._days)
            check, row = uuid.uuid4(), uuid.uuid4()
            self.admin.execute(
                "INSERT INTO daily_check (id, user_id, day) VALUES (%s, %s, %s)",
                [check, self.user_id, date(2030, 1, 1) + timedelta(days=number)],
            )
            self.admin.execute(
                "INSERT INTO outbox (id, user_id, daily_check_id, item_id, kind, scheduled_for, status, delivered_at)"
                " VALUES (%s, %s, %s, %s, 'reminder', %s, %s, %s)",
                [
                    row,
                    self.user_id,
                    check,
                    item_id,
                    NOW,
                    status,
                    NOW + timedelta(minutes=number) if status == "sent" else None,
                ],
            )
            rows.append(row)
        return rows

    def read(self, rows):
        """(status of the pending one, stale_at of the sent one)"""
        sent, pending = rows
        query = "SELECT status, stale_at FROM outbox WHERE id = %s"
        return self.admin.execute(query, [pending]).fetchone()[0], self.admin.execute(query, [sent]).fetchone()[1]


@pytest.fixture
def outbox(admin, user):
    return Outbox(admin, user)


def create(conn, user, on=FRIDAY):
    return items.create(conn, user, NOW, "x", dates={"on": items.Day(on, on)}).item_id


def repeating(conn, user):
    item_id = create(conn, user)
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "week")
    return item_id


def debt(conn, user):
    item_id = create(conn, user)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    ledger.record(conn, user, item_id, NOW, "principal", 500, f"principal:{item_id}")
    return item_id


def bill(conn, user):
    item_id = create(conn, user)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "month")
    return item_id


def revision(admin, item_id):
    return admin.execute("SELECT snooze_revision FROM follow_up WHERE item_id = %s", [item_id]).fetchone()[0]


def snooze(conn, admin, user, item_id, when=THEN):
    return follow_up.snooze(conn, user, item_id, when, "tomorrow", revision(admin, item_id))


# (how the item is made, what is then done to it at THEN)
CHANGES = {
    "done on a one-off": (create, lambda c, a, u, i: states.done(c, u, i, f"k:{i}", THEN)),
    "done on a repeating item": (repeating, lambda c, a, u, i: states.done(c, u, i, f"k:{i}", THEN)),
    "done with the rest paid": (debt, lambda c, a, u, i: ledger.done(c, u, i, f"k:{i}", THEN, rest="paid")),
    "the settling payment": (debt, lambda c, a, u, i: ledger.record(c, u, i, THEN, "repayment", 500, f"k:{i}")),
    "an occurrence payment": (
        bill,
        lambda c, a, u, i: ledger.record(c, u, i, THEN, "occurrence_payment", 100, f"k:{i}"),
    ),
    "drop": (create, lambda c, a, u, i: states.drop(c, u, i, THEN)),
    "drop with forgive": (debt, lambda c, a, u, i: ledger.drop(c, u, i, f"k:{i}", THEN, "forgive")),
    "snooze": (create, snooze),
    "skip once": (repeating, lambda c, a, u, i: follow_up.skip_once(c, u, i, THEN, FRIDAY)),
}


@pytest.mark.parametrize("name", CHANGES)
def test_a_change_voids_the_pending_row_and_marks_the_sent_one(conn, admin, user, outbox, name):
    make, change = CHANGES[name]
    item_id = make(conn, user)
    rows = outbox.queue(item_id)

    change(conn, admin, user, item_id)

    assert outbox.read(rows) == ("void", THEN)


def done_then_undo(c, a, u, i):
    done = states.done(c, u, i, f"k:{i}", THEN)
    return lambda: states.undo_done(c, u, i, done.completion_id, LATER)


def drop_then_undo(c, a, u, i):
    states.drop(c, u, i, THEN)
    return lambda: states.undo_drop(c, u, i, LATER)


def snooze_then_undo(c, a, u, i):
    snoozed = snooze(c, a, u, i)
    return lambda: follow_up.undo_snooze(c, u, i, LATER, snoozed)


def money_done_then_undo(c, a, u, i):
    done = ledger.done(c, u, i, f"k:{i}", THEN, rest="paid")
    return lambda: ledger.undo_done(c, u, i, done.completion_id, LATER)


def settle_then_reverse(c, a, u, i):
    entry = ledger.record(c, u, i, THEN, "repayment", 500, f"k:{i}")
    return lambda: ledger.reverse(c, u, entry.entry_id, LATER, f"back:{i}")


def pay_then_reverse(c, a, u, i):
    entry = ledger.record(c, u, i, THEN, "occurrence_payment", 100, f"k:{i}")
    return lambda: ledger.reverse(c, u, entry.entry_id, LATER, f"back:{i}")


def settle_then_lend_again(c, a, u, i):
    ledger.record(c, u, i, THEN, "repayment", 500, f"k:{i}")
    return lambda: ledger.record(c, u, i, LATER, "principal", 200, f"more:{i}")


# (how the item is made, the first change, which returns the undo)
UNDOS = {
    "undo done": (create, done_then_undo),
    "undo done on a repeating item": (repeating, done_then_undo),
    "undo drop": (create, drop_then_undo),
    "undo snooze": (create, snooze_then_undo),
    "undo a done that paid the rest": (debt, money_done_then_undo),
    "reverse the settling payment": (debt, settle_then_reverse),
    "reverse an occurrence payment": (bill, pay_then_reverse),
    "a new principal reopens": (debt, settle_then_lend_again),
}


@pytest.mark.parametrize("name", UNDOS)
def test_an_undo_marks_the_sent_row_and_voids_nothing(conn, admin, user, outbox, name):
    make, first = UNDOS[name]
    item_id = make(conn, user)
    undo = first(conn, admin, user, item_id)
    rows = outbox.queue(item_id)

    undo()

    assert outbox.read(rows) == ("pending", LATER)


def test_editing_the_title_of_an_open_item_does_neither(conn, user, outbox):
    item_id = create(conn, user)
    rows = outbox.queue(item_id)

    items.edit(conn, user, item_id, THEN, title="y")

    assert outbox.read(rows) == ("pending", None)


def test_a_settings_change_marks_no_snoozed_item(conn, admin, user, outbox):
    ids = [create(conn, user), create(conn, user)]
    for item_id in ids:
        snooze(conn, admin, user, item_id, NOW)
    rows = [outbox.queue(item_id) for item_id in ids]

    with as_user(conn, user), follow_up_store.changing_schedule(conn, user, THEN):
        pass

    assert [outbox.read(each) for each in rows] == [("pending", None)] * 2


def test_done_leaves_a_snoozed_waiter_unmarked(conn, admin, user, outbox):
    awaited, waiter = create(conn, user), create(conn, user)
    snooze(conn, admin, user, waiter, NOW)
    admin.execute(
        "UPDATE follow_up SET waits_for_item_id = %s, waits_since = %s, next_fire_at = NULL WHERE item_id = %s",
        [awaited, NOW, waiter],
    )
    rows = outbox.queue(waiter)

    states.done(conn, user, awaited, "k", THEN)

    assert outbox.read(rows) == ("pending", None)


SUNDAY, TUESDAY = date(2026, 3, 1), date(2026, 3, 3)


def lima(day: date, hour: int) -> datetime:
    return datetime.combine(day, time(hour), LIMA)


def reminded(admin, user, item_id, when, status):
    """A reminder of the item, fired and scheduled at `when`. Returns its id."""
    follow_up_id = admin.execute("SELECT id FROM follow_up WHERE item_id = %s", [item_id]).fetchone()[0]
    attempt, row = uuid.uuid4(), uuid.uuid4()
    admin.execute(
        "INSERT INTO follow_up_attempt (id, user_id, follow_up_id, kind, scheduled_for, fired_at)"
        " VALUES (%s, %s, %s, 'reminder', %s, %s)",
        [attempt, user, follow_up_id, when, when],
    )
    message_id = None
    if status == "sent":
        message_id = uuid.uuid4()
        admin.execute(
            "INSERT INTO sent_message (id, user_id, channel, provider_message_id, sent_at)"
            " VALUES (%s, %s, 'telegram', %s, %s)",
            [message_id, user, str(message_id), when],
        )
    admin.execute(
        "INSERT INTO outbox (id, user_id, attempt_id, item_id, kind, scheduled_for, status, delivered_at, message_id)"
        " VALUES (%s, %s, %s, %s, 'reminder', %s, %s, %s, %s)",
        [row, user, attempt, item_id, when, status, when if status == "sent" else None, message_id],
    )
    return row


def stored(admin, row):
    """(status, stale_at, message_id)"""
    query = "SELECT status, stale_at, message_id FROM outbox WHERE id = %s"
    return admin.execute(query, [row]).fetchone()


def line_state(conn, user, message_id, now):
    with as_user(conn, user):
        (line,) = messages.of_sent(conn, user, message_id, now).lines
    return line.state


def stands_on(admin, item_id):
    return admin.execute("SELECT first_day FROM item_date WHERE item_id = %s", [item_id]).fetchone()[0]


def daily(conn, user):
    item_id = create(conn, user, on=SUNDAY)
    follow_up.set_repeat(conn, user, item_id, lima(SUNDAY, 8), 1, "day")
    return item_id


@pytest.mark.parametrize("status", ["pending", "sent"])
def test_ticking_yesterday_leaves_todays_reminder(conn, admin, user, status):
    item_id = daily(conn, user)
    # 21:00 in Lima is already the next day in UTC.
    reminded(admin, user, item_id, lima(SUNDAY, 21), "sent")
    today = reminded(admin, user, item_id, lima(MON, 8), status)
    assert stands_on(admin, item_id) == SUNDAY

    states.done(conn, user, item_id, "sunday", lima(MON, 9), done_on=SUNDAY)

    assert stands_on(admin, item_id) == MON
    new_status, stale_at, message_id = stored(admin, today)
    assert (new_status, stale_at) == (status, None)
    if status == "sent":
        assert line_state(conn, user, message_id, lima(MON, 9)) == "live"

    states.done(conn, user, item_id, "monday", lima(MON, 10))

    assert stands_on(admin, item_id) == TUESDAY
    new_status, stale_at, message_id = stored(admin, today)
    if status == "pending":
        assert new_status == "void"
    else:
        assert stale_at == lima(MON, 10)
        assert line_state(conn, user, message_id, lima(MON, 10)) == "done"


@pytest.mark.parametrize("status", ["pending", "sent"])
def test_a_weekly_bill_done_late_is_silenced(conn, admin, user, status):
    item_id = create(conn, user, on=date(2026, 2, 27))
    ledger.set_money(conn, user, item_id, lima(SUNDAY, 8), "owe", "PEN")
    follow_up.set_repeat(conn, user, item_id, lima(SUNDAY, 8), 1, "week")
    row = reminded(admin, user, item_id, lima(MON, 8), status)

    states.done(conn, user, item_id, "late", lima(MON, 9))

    assert stands_on(admin, item_id) == FRIDAY
    new_status, stale_at, message_id = stored(admin, row)
    if status == "pending":
        assert new_status == "void"
    else:
        assert stale_at == lima(MON, 9)
        assert line_state(conn, user, message_id, lima(MON, 9)) == "done"


def moved(c, u, i):
    follow_up.reschedule(c, u, i, THEN, date(2026, 3, 7))


def kept(c, u, i):
    follow_up.keep(c, u, i, THEN)


@pytest.mark.parametrize("change", [kept, moved])
@pytest.mark.parametrize("make", [create, repeating], ids=["a one-off", "a repeating item"])
@pytest.mark.parametrize("snoozed", [True, False], ids=["snoozed", "not snoozed"])
def test_ending_a_snooze_marks_the_sent_row(conn, admin, user, outbox, change, make, snoozed):
    item_id = make(conn, user)
    if snoozed:
        snooze(conn, admin, user, item_id, NOW)
    rows = outbox.queue(item_id)

    change(conn, user, item_id)

    assert outbox.read(rows) == ("pending", THEN if snoozed else None)


@pytest.mark.parametrize("was_private", [False, True], ids=["locked now", "locked before"])
def test_locking_an_item_marks_the_sent_row(conn, user, outbox, was_private):
    item_id = create(conn, user)
    if was_private:
        items.edit(conn, user, item_id, NOW, is_private=True)
    rows = outbox.queue(item_id)

    items.edit(conn, user, item_id, THEN, is_private=True)

    assert outbox.read(rows) == ("pending", None if was_private else THEN)


def yesterday_ticked(conn, admin, user):
    """A daily item reminded today, then yesterday's ticked: (item, today's message, the completion)."""
    item_id = daily(conn, user)
    reminded(admin, user, item_id, lima(SUNDAY, 21), "sent")
    row = reminded(admin, user, item_id, lima(MON, 8), "sent")
    done = states.done(conn, user, item_id, "sunday", lima(MON, 9), done_on=SUNDAY)
    return item_id, stored(admin, row)[2], done.completion_id


def test_skipping_today_after_ticking_yesterday_reads_skipped(conn, admin, user):
    item_id, message_id, _ = yesterday_ticked(conn, admin, user)

    follow_up.skip_once(conn, user, item_id, lima(MON, 10), MON)

    assert line_state(conn, user, message_id, lima(MON, 10)) == "skipped"


def test_undoing_yesterday_leaves_today_done(conn, admin, user):
    item_id, message_id, yesterday = yesterday_ticked(conn, admin, user)
    states.done(conn, user, item_id, "monday", lima(MON, 10))

    states.undo_done(conn, user, item_id, yesterday, lima(MON, 11))

    assert line_state(conn, user, message_id, lima(MON, 11)) == "done"


def test_paying_the_oldest_date_of_a_bill_updates_what_it_owes(conn, admin, user):
    last = MON - timedelta(days=7)
    item_id = create(conn, user, on=last)
    ledger.set_money(conn, user, item_id, lima(last, 8), "owe", "PEN")
    follow_up.set_repeat(conn, user, item_id, lima(last, 8), 1, "week")
    row = reminded(admin, user, item_id, lima(MON, 8), "sent")

    states.done(conn, user, item_id, "oldest", lima(MON, 9))

    _, stale_at, message_id = stored(admin, row)
    assert stale_at == lima(MON, 9)
    with as_user(conn, user):
        (line,) = messages.of_sent(conn, user, message_id, lima(MON, 9)).lines
    assert (line.state, line.owed) == ("live", (MON,))


def test_paying_again_a_date_before_one_already_paid_reads_done(conn, admin, user):
    last = MON - timedelta(days=7)
    item_id = create(conn, user, on=last)
    ledger.set_money(conn, user, item_id, lima(last, 8), "owe", "PEN")
    follow_up.set_repeat(conn, user, item_id, lima(last, 8), 1, "week")
    oldest = states.done(conn, user, item_id, "oldest", lima(MON, 9))
    states.done(conn, user, item_id, "newest", lima(MON, 10))
    states.undo_done(conn, user, item_id, oldest.completion_id, lima(MON, 11))
    row = reminded(admin, user, item_id, lima(TUESDAY, 8), "sent")

    states.done(conn, user, item_id, "again", lima(TUESDAY, 9))

    assert line_state(conn, user, stored(admin, row)[2], lima(TUESDAY, 9)) == "done"


def test_ticking_again_a_day_before_one_already_ticked_reads_done(conn, admin, user):
    item_id = daily(conn, user)
    yesterday = states.done(conn, user, item_id, "sunday", lima(MON, 9), done_on=SUNDAY)
    states.done(conn, user, item_id, "monday", lima(MON, 10))
    states.undo_done(conn, user, item_id, yesterday.completion_id, lima(MON, 11))
    row = reminded(admin, user, item_id, lima(MON, 14), "sent")

    states.done(conn, user, item_id, "again", lima(MON, 15), done_on=SUNDAY)

    assert line_state(conn, user, stored(admin, row)[2], lima(MON, 15)) == "done"


def asked_today(admin, conn, user):
    """A daily item still on Sunday, with Sunday's reminder sent and a question pending since Monday 8."""
    item_id = daily(conn, user)
    reminded(admin, user, item_id, lima(SUNDAY, 21), "sent")
    row = reminded(admin, user, item_id, lima(MON, 8), "pending")
    admin.execute("UPDATE outbox SET kind = 'ask' WHERE id = %s", [row])
    admin.execute("UPDATE follow_up_attempt SET kind = 'ask' WHERE scheduled_for = %s", [lima(MON, 8)])
    return item_id, row


def kinds(admin, row):
    """(status, kind of the message, kind of its attempt)"""
    query = (
        "SELECT o.status, o.kind, a.kind FROM outbox AS o JOIN follow_up_attempt AS a ON a.id = o.attempt_id"
        " WHERE o.id = %s"
    )
    return admin.execute(query, [row]).fetchone()


def send(conn, user, now):
    channel = FakeChannel()
    delivery.send_next(
        conn, user, FixedClock(now), channel, {}, delivery.Retry(timedelta(minutes=1), timedelta(minutes=30))
    )
    return channel


def test_a_question_about_the_next_date_is_sent_as_a_reminder(database, conn, admin, user):
    item_id, row = asked_today(admin, conn, user)

    states.done(conn, user, item_id, "sunday", lima(MON, 9), done_on=SUNDAY)

    assert kinds(admin, row) == ("pending", "reminder", "reminder")
    assert len(send(conn, user, lima(MON, 20)).calls) == 1
    assert kinds(admin, row) == ("sent", "reminder", "reminder")

    with connect(database, "ticker") as ticking:
        ticker.tick(ticking, FixedClock(lima(TUESDAY, 20)), {})
    query = "SELECT kind FROM outbox WHERE item_id = %s AND status = 'pending' AND scheduled_for > %s"
    assert admin.execute(query, [item_id, lima(TUESDAY, 0)]).fetchall() == [("reminder",)]


@pytest.mark.parametrize("answer", ["keep", "edit"])
@pytest.mark.parametrize("then_done", [False, True], ids=["alone", "before the tick"])
def test_keeping_or_editing_still_voids_the_question(conn, admin, user, answer, then_done):
    item_id, row = asked_today(admin, conn, user)

    if answer == "keep":
        follow_up.keep(conn, user, item_id, lima(MON, 9))
    else:
        items.edit(conn, user, item_id, lima(MON, 9), title="y")
    if then_done:
        states.done(conn, user, item_id, "sunday", lima(MON, 9), done_on=SUNDAY)

    assert send(conn, user, lima(MON, 20)).calls == []
    assert kinds(admin, row) == ("void", "ask", "ask")
