"""Bills that repeat: payments, done, reversals and what is still owed (spec-follow-up.md section 6)."""

import uuid
from collections.abc import Iterator
from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

import psycopg
import pytest

from brain import availability, follow_up, follow_up_store, items, ledger, lists
from brain.db.session import as_user
from brain.errors import NotFound
from conftest import USER_A, USER_B, connect
from seed import SEEDS

LIMA = ZoneInfo("America/Lima")
AMOUNT = Decimal("100")


def day(number: int, month: int = 3) -> date:
    return date(2026, month, number)


def at(on: date, hour: int = 10) -> datetime:
    return datetime.combine(on, time(hour), LIMA)


# Monday 2 March 2026. The bill of the 15th has January and February unpaid.
TODAY = day(2)
NOW = at(TODAY)


@pytest.fixture(autouse=True)
def no_holidays(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(follow_up_store, "_holidays", dict)


@pytest.fixture
def database(fresh_database: str) -> str:
    with psycopg.connect(fresh_database) as admin:
        SEEDS["app_user"](admin, USER_A)
        SEEDS["app_user"](admin, USER_B)
    with connect(fresh_database, "app") as conn, as_user(conn, USER_A):
        availability.seed_week_in(conn, USER_A, NOW)
    return fresh_database


@pytest.fixture
def conn(database: str) -> Iterator[psycopg.Connection]:
    with connect(database, "app") as conn:
        yield conn


FIRST_DUE = day(15, 1)


def create(conn: psycopg.Connection, on: date) -> uuid.UUID:
    return items.create(conn, USER_A, NOW, "x", dates={"on": items.Day(on, on)}).item_id


def bill(conn: psycopg.Connection, on: date = FIRST_DUE) -> uuid.UUID:
    item_id = create(conn, on)
    ledger.set_money(conn, USER_A, item_id, NOW, "owe", "PEN")
    follow_up.set_repeat(conn, USER_A, item_id, NOW, 1, "month")
    return item_id


def pay(conn: psycopg.Connection, item_id: uuid.UUID, key: str, on: date = TODAY) -> ledger.Recorded:
    return ledger.record(conn, USER_A, item_id, at(on), "occurrence_payment", AMOUNT, key)


def run(database: str, query: str, params: list) -> list[tuple]:
    with psycopg.connect(database) as admin:
        return admin.execute(query, params).fetchall()


def item_day(database: str, item_id: uuid.UUID) -> date:
    return run(database, "SELECT first_day FROM item_date WHERE item_id = %s", [item_id])[0][0]


def closed(database: str, item_id: uuid.UUID) -> list[date]:
    query = "SELECT occurrence_on FROM completion WHERE item_id = %s AND undone_at IS NULL ORDER BY occurrence_on"
    return [row[0] for row in run(database, query, [item_id])]


def owed(conn: psycopg.Connection, item_id: uuid.UUID, on: date = TODAY) -> list[date]:
    return follow_up.owed(conn, USER_A, item_id, at(on))


def test_m16_two_payments_close_two_months_and_leave_the_bill_open(conn: psycopg.Connection, database: str) -> None:
    item_id = bill(conn)

    pay(conn, item_id, "one")
    pay(conn, item_id, "two")

    assert closed(database, item_id) == [day(15, 1), day(15, 2)]
    assert item_day(database, item_id) == day(15)
    assert run(database, "SELECT state FROM item WHERE id = %s", [item_id]) == [("open",)]
    assert len(ledger.history(conn, USER_A, item_id)) == 2


def test_m23_a_repeating_bill_is_no_part_of_the_totals(conn: psycopg.Connection) -> None:
    item_id = bill(conn)
    debt = create(conn, day(20))
    ledger.set_money(conn, USER_A, debt, NOW, "owe", "PEN")
    ledger.record(conn, USER_A, debt, NOW, "principal", 500, "principal")
    before = ledger.totals(conn, USER_A)

    pay(conn, item_id, "one")
    pay(conn, item_id, "two")

    assert before == ledger.totals(conn, USER_A) == ledger.Totals({("owe", "PEN"): 500}, [])


def test_a_payment_by_person_still_finds_a_repeating_bill(conn: psycopg.Connection) -> None:
    item_id = bill(conn)
    person_id = lists.add(conn, USER_A, "person", "P")
    items.add_person(conn, USER_A, item_id, NOW, person_id, "counterparty")

    assert ledger.open_with(conn, USER_A, person_id, "owe") == [item_id]


def test_n9_one_payment_closes_the_oldest_of_two_unpaid_months(conn: psycopg.Connection, database: str) -> None:
    item_id = bill(conn)
    assert owed(conn, item_id) == [day(15, 1), day(15, 2)]

    pay(conn, item_id, "one")

    assert closed(database, item_id) == [day(15, 1)]
    assert owed(conn, item_id) == [day(15, 2)]


def test_the_same_payment_twice_moves_the_date_once(conn: psycopg.Connection, database: str) -> None:
    item_id = bill(conn)

    first, second = pay(conn, item_id, "one"), pay(conn, item_id, "one")

    assert (first.new, second.new, first.entry_id) == (True, False, second.entry_id)
    assert item_day(database, item_id) == day(15, 2)
    assert closed(database, item_id) == [day(15, 1)]


def test_a_reversal_restores_the_date_and_a_repeat_of_it_changes_nothing(
    conn: psycopg.Connection, database: str
) -> None:
    item_id = bill(conn)
    entry_id = pay(conn, item_id, "one").entry_id
    pay(conn, item_id, "two")

    ledger.reverse(conn, USER_A, entry_id, at(TODAY, 11), "back")
    assert item_day(database, item_id) == day(15, 1)
    pay(conn, item_id, "three")
    ledger.reverse(conn, USER_A, entry_id, at(TODAY, 12), "back")

    assert item_day(database, item_id) == day(15)
    assert closed(database, item_id) == [day(15, 1), day(15, 2)]


def test_an_undo_of_a_payment_reverses_the_entry_and_moves_the_date_back(
    conn: psycopg.Connection, database: str
) -> None:
    item_id = bill(conn)
    recorded = pay(conn, item_id, "one")

    assert ledger.undo_done(conn, USER_A, item_id, recorded.completion_id, at(TODAY, 11))
    assert not ledger.undo_done(conn, USER_A, item_id, recorded.completion_id, at(TODAY, 12))

    assert item_day(database, item_id) == day(15, 1)
    assert closed(database, item_id) == []
    assert [entry.entry_type for entry in ledger.history(conn, USER_A, item_id)] == [
        "occurrence_payment",
        "reversal",
    ]


def test_only_the_reversed_month_of_a_moved_bill_is_owed(conn: psycopg.Connection, database: str) -> None:
    item_id = bill(conn)
    january = pay(conn, item_id, "january").entry_id
    follow_up.reschedule(conn, USER_A, item_id, NOW, day(18, 2))

    pay(conn, item_id, "february")
    ledger.reverse(conn, USER_A, january, at(TODAY, 11), "back")

    assert closed(database, item_id) == [day(15, 2)]
    assert owed(conn, item_id) == [day(15, 1)]


def test_a_snoozed_bill_paid_early_follows_its_next_date(conn: psycopg.Connection, database: str) -> None:
    item_id = bill(conn, day(15))
    run(
        database,
        "UPDATE follow_up SET paused_until = %s, snooze_count = 2 WHERE item_id = %s RETURNING 1",
        [at(day(20, 5)), item_id],
    )

    pay(conn, item_id, "early")

    query = "SELECT paused_until, snooze_count, last_response_at FROM follow_up WHERE item_id = %s"
    assert run(database, query, [item_id]) == [(None, 0, NOW)]
    assert follow_up.next_reminder(conn, USER_A, item_id).astimezone(LIMA).date() == day(15, 4)


def test_done_closes_the_oldest_month_with_no_entry(conn: psycopg.Connection, database: str) -> None:
    item_id = bill(conn)
    with pytest.raises(ValueError, match="no rest"):
        ledger.done(conn, USER_A, item_id, "done", NOW, rest="paid")

    ledger.done(conn, USER_A, item_id, "done", NOW)

    assert closed(database, item_id) == [day(15, 1)]
    assert item_day(database, item_id) == day(15, 2)
    assert ledger.history(conn, USER_A, item_id) == []


def test_money_a_repeating_item_cannot_take_is_refused_in_words(conn: psycopg.Connection) -> None:
    item_id = create(conn, day(15))
    follow_up.set_repeat(conn, USER_A, item_id, NOW, 1, "month")

    with pytest.raises(ValueError, match="a repeating item cannot take this money"):
        ledger.set_money(conn, USER_A, item_id, NOW, "held", "PEN")


def test_owed_is_only_for_a_repeating_bill_of_the_user(conn: psycopg.Connection) -> None:
    one_off = create(conn, day(15))
    with pytest.raises(ValueError, match="not a repeating bill"):
        owed(conn, one_off)
    item_id = bill(conn)
    assert owed(conn, item_id, day(14, 1)) == []
    with pytest.raises(NotFound):
        follow_up.owed(conn, USER_B, item_id, NOW)
