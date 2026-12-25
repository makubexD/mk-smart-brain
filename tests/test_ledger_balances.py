"""Balances, totals and payment by person (spec-ledger.md sections 5 and 8)."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import psycopg
import pytest

from brain import follow_up, items, ledger, lists, views
from brain.errors import NotFound
from conftest import USER_A, USER_B, connect
from seed import row_id

PERSON, PROJECT = row_id(USER_A, "person"), row_id(USER_A, "project")
SEEDED = row_id(USER_A, "item")
AT = datetime(2026, 1, 10, 17, 0, tzinfo=UTC)


@pytest.fixture
def conn(seeded_database):
    with connect(seeded_database, "app") as conn:
        yield conn


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        yield conn


@pytest.fixture
def empty(admin):
    """Without the seeded advance, so that totals hold only what a test makes."""
    admin.execute("UPDATE item SET state = 'dropped', closed_at = %s WHERE id = %s", [AT, SEEDED])


def money(conn, direction="owe", amount=None, currency="PEN", total=None, at=AT, title="Pagar", **fields):
    item_id = items.create(conn, USER_A, at, title, **fields).item_id
    ledger.set_money(conn, USER_A, item_id, at, direction, currency, total)
    if amount:
        ledger.record(conn, USER_A, item_id, at, "principal", amount, f"first {item_id}")
    return item_id


def pay(conn, item_id, amount):
    ledger.record(conn, USER_A, item_id, AT, "repayment", amount, f"paid {item_id} {amount}")


def person(conn, name):
    return lists.add(conn, USER_A, "person", name)


def with_(person_id):
    return [(person_id, "counterparty")]


def test_a_balance_with_no_amount_is_missing_and_in_no_total(conn, empty):
    item_id = money(conn)

    assert ledger.balance(conn, USER_A, item_id) == ledger.Balance("owe", "PEN", 0, True, None, None)
    assert views.get(conn, USER_A, item_id).item.state == "open"
    assert ledger.totals(conn, USER_A) == ledger.Totals({}, [item_id])


def test_an_advance_paid_in_full_has_nothing_left_and_stays_open(conn, empty):
    item_id = money(conn, "advance", 300, total=1000)
    before = ledger.balance(conn, USER_A, item_id)
    assert (before.outstanding, before.agreed_total, before.left_to_pay) == (300, 1000, 700)
    assert "700" not in repr(before)

    ledger.record(conn, USER_A, item_id, AT, "principal", 700, "rest of it")

    assert ledger.balance(conn, USER_A, item_id).left_to_pay == 0
    assert views.get(conn, USER_A, item_id).item.state == "open"
    assert ledger.totals(conn, USER_A).sums == {("advance", "PEN"): 1000}


def test_a_dropped_item_is_in_no_total_and_takes_no_entry(conn, empty):
    item_id = money(conn, amount=500, people=with_(PERSON))
    ledger.drop(conn, USER_A, item_id, "k1", AT, balance="keep")

    assert ledger.totals(conn, USER_A) == ledger.Totals({}, [])
    assert ledger.open_with(conn, USER_A, PERSON, "owe") == []
    with pytest.raises(ValueError):
        pay(conn, item_id, 100)


def test_two_debts_to_one_person_are_both_offered(conn, empty):
    other = person(conn, "Luis")
    first = money(conn, amount=100, people=with_(PERSON))
    second = money(conn, amount=200, people=with_(PERSON), at=AT + timedelta(minutes=1))
    dollars = money(conn, amount=50, currency="USD", people=with_(PERSON), at=AT + timedelta(minutes=2))
    money(conn, "owed", 10, people=with_(PERSON))
    money(conn, amount=10, people=with_(other))
    money(conn, amount=10, people=[(PERSON, "for")])

    assert ledger.open_with(conn, USER_A, PERSON, "owe", "PEN") == [first, second]
    assert ledger.open_with(conn, USER_A, PERSON, "owe") == [first, second, dollars]
    assert ledger.open_with(conn, USER_A, PERSON, "held") == []


@pytest.mark.parametrize("fields", [(None, "owe"), (PERSON, "lent"), (PERSON, "owe", "pen")], ids=str)
def test_a_payment_by_person_needs_a_person_a_direction_and_a_currency(conn, fields):
    with pytest.raises(ValueError):
        ledger.open_with(conn, USER_A, *fields)


def test_totals_keep_directions_and_currencies_apart(conn, empty):
    project = lists.add(conn, USER_A, "project", "Viaje")
    money(conn, amount=100, people=with_(PERSON), project_id=project)
    money(conn, amount=Decimal("0.50"))
    money(conn, amount=7, currency="USD", people=with_(PERSON))
    money(conn, "held", 2000, people=with_(PERSON))
    unknown = money(conn, people=with_(PERSON), project_id=project)
    paid = money(conn, amount=30)
    pay(conn, paid, 30)

    assert ledger.totals(conn, USER_A) == ledger.Totals(
        {("owe", "PEN"): Decimal("100.50"), ("owe", "USD"): 7, ("held", "PEN"): 2000}, [unknown]
    )
    assert ledger.totals(conn, USER_A, person_id=PERSON).sums == {
        ("owe", "PEN"): 100,
        ("owe", "USD"): 7,
        ("held", "PEN"): 2000,
    }
    assert ledger.totals(conn, USER_A, project_id=project) == ledger.Totals({("owe", "PEN"): 100}, [unknown])
    assert ledger.totals(conn, USER_A, person(conn, "Luis"), project) == ledger.Totals({}, [])


def test_another_users_items_are_absent(conn):
    theirs = row_id(USER_B, "item")

    # Each user has the seeded advance of 100.
    assert ledger.totals(conn, USER_A) == ledger.Totals({("advance", "PEN"): 100}, [])
    assert ledger.totals(conn, USER_A, person_id=row_id(USER_B, "person")) == ledger.Totals({}, [])
    assert ledger.totals(conn, USER_A, project_id=row_id(USER_B, "project")) == ledger.Totals({}, [])
    assert ledger.open_with(conn, USER_A, row_id(USER_B, "person"), "advance") == []
    with pytest.raises(NotFound):
        ledger.balance(conn, USER_A, theirs)


def test_an_item_without_money_has_no_balance(conn):
    bare = items.create(conn, USER_A, AT, "Llamar").item_id

    with pytest.raises(ValueError):
        ledger.balance(conn, USER_A, bare)


# spec-ledger.md section 8, the shape check: rows 3, 4, 6, 10 and 12, with invented names and amounts.
@pytest.mark.parametrize(
    "direction, currency, amount, detail",
    [
        ("owe", "USD", 900, {"due": date(2026, 2, 28)}),
        ("owe", "USD", 150, {"note": "a la cuenta de ahorros"}),
        ("held", "PEN", 2000, {}),
        ("advance", "PEN", 4000, {"project": "remodelación"}),
        ("owed", "PEN", 80, {"due": date(2026, 1, 31)}),
    ],
    ids=["3", "4", "6", "10", "12"],
)
def test_the_shape_of_the_examples(conn, empty, direction, currency, amount, detail):
    friend = person(conn, "Marta")
    fields = {"people": with_(friend)}
    if "note" in detail:
        fields["note"] = detail["note"]
    if "project" in detail:
        fields["project_id"] = lists.add(conn, USER_A, "project", detail["project"])

    item_id = money(conn, direction, amount, currency, **fields)
    if "due" in detail:
        items.set_date(conn, USER_A, item_id, AT, "due", items.Day(detail["due"], detail["due"]))

    assert ledger.balance(conn, USER_A, item_id) == ledger.Balance(direction, currency, amount, False, None, None)
    assert ledger.totals(conn, USER_A, person_id=friend).sums == {(direction, currency): amount}
    view = views.get(conn, USER_A, item_id)
    assert view.item.note == detail.get("note")
    assert (view.project and view.project.name) == detail.get("project")


def test_an_advance_paid_above_its_total_has_nothing_left(conn, empty):
    item_id = money(conn, "advance", 1200, total=1000)

    balance = ledger.balance(conn, USER_A, item_id)

    assert (balance.outstanding, balance.left_to_pay) == (1200, 0)


def test_open_balances_lists_each_open_money_item_oldest_first(conn, empty):
    assert ledger.open_balances(conn, USER_A) == []

    owe = money(conn, "owe", 100)
    owed = money(conn, "owed", 80, at=AT + timedelta(minutes=1))
    held = money(conn, "held", Decimal("2000.50"), "USD", at=AT + timedelta(minutes=2))
    advance = money(conn, "advance", 300, at=AT + timedelta(minutes=3))
    unknown = money(conn, at=AT + timedelta(minutes=4))
    pay(conn, money(conn, "owe", 30), 30)  # done
    bill = money(conn, "owe")
    follow_up.set_repeat(conn, USER_A, bill, AT, 1, "month")

    found = ledger.open_balances(conn, USER_A)

    assert [(each.item_id, each.direction, each.currency, each.outstanding, each.missing) for each in found] == [
        (owe, "owe", "PEN", 100, False),
        (owed, "owed", "PEN", 80, False),
        (held, "held", "USD", Decimal("2000.50"), False),
        (advance, "advance", "PEN", 300, False),
        (unknown, "owe", "PEN", 0, True),
    ]
    assert "2000.50" not in repr(found)


def test_open_balances_hold_only_the_users_items(conn):
    assert [each.item_id for each in ledger.open_balances(conn, USER_A)] == [SEEDED]
