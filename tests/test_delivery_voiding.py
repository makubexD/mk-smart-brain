"""Every change that ends or holds back an item's messages voids and marks them (spec-delivery.md section 3)."""

import uuid
from datetime import date, datetime, time, timedelta
from itertools import count
from zoneinfo import ZoneInfo

import psycopg
import pytest

from brain import availability, follow_up, follow_up_store, items, ledger, states
from brain.db.session import as_user
from conftest import connect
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
