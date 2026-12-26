"""Recording, reversing and listing entries from Python (spec-ledger.md sections 3 to 5 and 9)."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import psycopg
import pytest

from brain import accounts, items, ledger, views
from brain.db.session import as_user
from brain.errors import AboveBalance, HeldOpen, NotFound
from conftest import USER_A, USER_B, connect
from seed import row_id

PERSON = row_id(USER_A, "person")
SEEDED, ENTRY = row_id(USER_A, "item"), row_id(USER_A, "ledger_entry")
AT = datetime(2026, 1, 10, 17, 0, tzinfo=UTC)
LATER = AT + timedelta(hours=1)
TODAY = date(2026, 1, 10)


@pytest.fixture
def conn(seeded_database):
    with connect(seeded_database, "app") as conn:
        accounts.set_timezone(conn, USER_A, "America/Lima", AT)
        yield conn


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        yield conn


def money(conn, direction="owe", currency="PEN", **fields):
    item_id = items.create(conn, USER_A, AT, "Pagar", **fields).item_id
    ledger.set_money(conn, USER_A, item_id, AT, direction, currency)
    return item_id


def record(conn, item_id, entry_type="principal", amount=500, key=None, at=AT, **fields):
    key = key or f"{entry_type}-{amount}"
    return ledger.record(conn, USER_A, item_id, at, entry_type, amount, key, **fields)


def state(conn, item_id):
    return views.get(conn, USER_A, item_id).item.state


def left(admin, item_id):
    query = "SELECT outstanding, currency, missing FROM item_balance WHERE item_id = %s"
    return admin.execute(query, [item_id]).fetchone()


def everything(admin, item_id):
    query = "SELECT id, entry_type, amount, currency FROM ledger_entry WHERE item_id = %s ORDER BY id"
    money = "SELECT direction, currency FROM money WHERE item_id = %s"
    return admin.execute(query, [item_id]).fetchall(), admin.execute(money, [item_id]).fetchall()


@pytest.fixture
def debt(conn):
    """500 owed, 200 and 100 paid: 200 left."""
    item_id = money(conn)
    entries = [record(conn, item_id), record(conn, item_id, "repayment", 200)]
    entries.append(record(conn, item_id, "repayment", 100))
    return item_id, [entry.entry_id for entry in entries]


def test_the_last_payment_closes_the_debt_and_a_retry_says_so_too(conn, admin, debt):
    item_id, _ = debt
    assert (left(admin, item_id)[0], state(conn, item_id)) == (200, "open")

    paid = record(conn, item_id, "repayment", 200, key="last")

    assert paid.new and paid.completion_id and not paid.reopened
    assert state(conn, item_id) == "done"
    assert [c.id for c in views.get(conn, USER_A, item_id).completions] == [paid.completion_id]

    again = record(conn, item_id, "repayment", 200, key="last", at=LATER)

    assert (again.entry_id, again.new, again.completion_id) == (paid.entry_id, False, paid.completion_id)
    assert len(ledger.history(conn, USER_A, item_id)) == 4


def test_a_payment_above_the_balance_says_what_is_left(conn, admin, debt):
    item_id, _ = debt

    with pytest.raises(AboveBalance) as error:
        record(conn, item_id, "repayment", Decimal("200.01"))

    assert (error.value.left, error.value.currency) == (200, "PEN")
    assert "200" not in repr(error.value)
    assert left(admin, item_id)[0] == 200


@pytest.mark.parametrize("which", ["the settling one", "an earlier one"])
def test_reversing_a_payment_reopens_a_settled_item(conn, admin, debt, which):
    item_id, entries = debt
    last = record(conn, item_id, "repayment", 200, key="last")
    entry_id = last.entry_id if which == "the settling one" else entries[1]

    reversal = ledger.reverse(conn, USER_A, entry_id, LATER, "undo it")

    assert reversal.new and reversal.reopened and reversal.completion_id is None
    assert (left(admin, item_id)[0], state(conn, item_id)) == (200, "open")
    assert views.get(conn, USER_A, item_id).completions[0].undone_at == LATER
    again = ledger.reverse(conn, USER_A, entry_id, LATER, "undo it")
    assert (again.entry_id, again.new) == (reversal.entry_id, False)


def test_reversing_the_only_principal_leaves_the_amount_missing(conn, admin):
    item_id = money(conn)
    principal = record(conn, item_id)

    ledger.reverse(conn, USER_A, principal.entry_id, AT, "undo it")

    assert (left(admin, item_id), state(conn, item_id)) == ((0, "PEN", True), "open")


@pytest.mark.parametrize("key", ["ledger:x", "fix:x", "rest:x", "undo:x", "", None, "a\0b", "x" * 201], ids=repr)
def test_a_reserved_or_unstorable_key_is_refused(conn, admin, key):
    with pytest.raises(ValueError):
        ledger.record(conn, USER_A, SEEDED, AT, "principal", 1, key)
    with pytest.raises(ValueError):
        ledger.reverse(conn, USER_A, ENTRY, AT, key)

    assert len(everything(admin, SEEDED)[0]) == 1


def test_the_day_is_the_users_and_not_after_today(conn):
    item_id = money(conn)
    # 04:00 UTC is still the 10th in Lima.
    night = datetime(2026, 1, 11, 4, 0, tzinfo=UTC)

    record(conn, item_id, at=night)
    record(conn, item_id, amount=1, at=night, occurred_on=date(2025, 12, 31))

    assert sorted(e.occurred_on for e in ledger.history(conn, USER_A, item_id)) == [date(2025, 12, 31), TODAY]
    for day in (date(2026, 1, 11), datetime(2026, 1, 9, tzinfo=UTC)):
        with pytest.raises(ValueError):
            record(conn, item_id, amount=2, at=night, occurred_on=day)


@pytest.mark.parametrize(
    "amount",
    [7.5, True, "7", Decimal("NaN"), Decimal("Infinity"), 0, -7, Decimal("7.001"), 10**14, None],
    ids=repr,
)
def test_a_bad_amount_is_refused(conn, admin, amount):
    with pytest.raises(ValueError) as error:
        ledger.record(conn, USER_A, SEEDED, AT, "principal", amount, "k1")

    assert "7" not in str(error.value)
    assert len(everything(admin, SEEDED)[0]) == 1


@pytest.mark.parametrize(
    "call",
    [
        lambda c: ledger.record(c, USER_A, row_id(USER_B, "item"), AT, "principal", 1, "k1"),
        lambda c: ledger.reverse(c, USER_A, row_id(USER_B, "ledger_entry"), AT, "k1"),
        lambda c: ledger.history(c, USER_A, row_id(USER_B, "item")),
    ],
    ids=["record", "reverse", "history"],
)
def test_another_users_item_or_entry_is_not_found(conn, call):
    with pytest.raises(NotFound):
        call(conn)


def test_an_item_without_money_or_a_key_of_another_item_raises(conn):
    bare = items.create(conn, USER_A, AT, "Llamar").item_id
    other = money(conn)

    with pytest.raises(ValueError):
        record(conn, bare)
    with pytest.raises(ValueError):
        ledger.history(conn, USER_A, bare)
    with pytest.raises(ValueError):
        ledger.record(conn, USER_A, other, AT, "principal", 100, "test")


def test_a_wrong_currency_is_fixed_in_one_step(conn, admin):
    item_id = money(conn)
    principal = record(conn, item_id, occurred_on=date(2026, 1, 3))

    ledger.set_money(conn, USER_A, item_id, LATER, "owe", "USD")
    ledger.set_money(conn, USER_A, item_id, LATER, "owe", "USD")  # a retry

    assert left(admin, item_id) == (500, "USD", False)
    first, reversal, rewritten = ledger.history(conn, USER_A, item_id)
    assert (first.id, first.reversed) == (principal.entry_id, True)
    assert (reversal.entry_type, reversal.reverses_entry_id) == ("reversal", first.id)
    assert (rewritten.entry_type, rewritten.amount, rewritten.currency, rewritten.reversed) == (
        "principal",
        500,
        "USD",
        False,
    )
    assert rewritten.occurred_on == date(2026, 1, 3)
    assert "500" not in repr(rewritten)


@pytest.mark.parametrize(
    "case",
    ["a second live entry", "the direction too", "another principal instead"],
)
def test_the_one_step_fix_is_refused(conn, admin, case):
    item_id = money(conn)
    record(conn, item_id)
    if case == "a second live entry":
        record(conn, item_id, "repayment", 1)
    if case == "another principal instead":
        record(conn, item_id, amount=1)
    before = everything(admin, item_id)

    with pytest.raises(ValueError):
        ledger.set_money(conn, USER_A, item_id, LATER, "owed" if case == "the direction too" else "owe", "USD")

    assert everything(admin, item_id) == before


def test_a_refused_currency_fix_writes_nothing(conn, admin):
    soles = money(conn, "held", people=[(PERSON, "counterparty")])
    dollars = money(conn, "held", "USD", people=[(PERSON, "counterparty")])
    record(conn, dollars, key="deposit")
    before = everything(admin, dollars)

    with pytest.raises(HeldOpen) as error:
        ledger.set_money(conn, USER_A, dollars, LATER, "held", "PEN")

    assert error.value.item_id == soles
    assert everything(admin, dollars) == before


@pytest.mark.parametrize("entry_type", [None, 1], ids=str)
def test_an_entry_type_is_a_word(conn, admin, entry_type):
    with pytest.raises(ValueError):
        ledger.record(conn, USER_A, SEEDED, AT, entry_type, 1, "k1")

    assert len(everything(admin, SEEDED)[0]) == 1


def pay_above(conn, item_id, amount, key="above", user_id=USER_A):
    with as_user(conn, user_id):
        return ledger.pay_above_in(conn, user_id, item_id, AT, Decimal(amount), key)


def keyed(conn, key):
    with as_user(conn, USER_A):
        return ledger.keyed_entry_in(conn, USER_A, key)


def test_paying_above_raises_the_debt_by_the_difference(conn, admin):
    item_id = money(conn)
    record(conn, item_id, amount=100)

    pay_above(conn, item_id, 120)

    assert (keyed(conn, "above:up"), keyed(conn, "above")) == (("adjustment_up", 20), ("repayment", 120))
    assert (left(admin, item_id)[0], state(conn, item_id)) == (0, "done")


def test_the_same_request_above_the_balance_writes_once(conn, admin):
    item_id = money(conn)
    record(conn, item_id, amount=100)
    first = pay_above(conn, item_id, 120)

    again = pay_above(conn, item_id, 120)

    assert (again.new, again.entry_id) == (False, first.entry_id)
    assert len(everything(admin, item_id)[0]) == 3


def test_raising_from_nothing_left_records_both(conn, admin):
    item_id = money(conn)
    record(conn, item_id, amount=100)
    raised = record(conn, item_id, "adjustment_up", 20)
    record(conn, item_id, "repayment", 100)
    ledger.reverse(conn, USER_A, raised.entry_id, LATER, "reversed:1")

    pay_above(conn, item_id, 30)

    assert (keyed(conn, "above:up"), keyed(conn, "above")) == (("adjustment_up", 30), ("repayment", 30))


def test_the_raise_is_undone_when_the_payment_fails(conn, admin, monkeypatch):
    item_id = money(conn)
    record(conn, item_id, amount=100)
    before = everything(admin, item_id)
    real = ledger.record_in

    def failing(*args, **kwargs):
        if args[4] == "repayment":
            raise ValueError("invented failure")
        return real(*args, **kwargs)

    monkeypatch.setattr(ledger, "record_in", failing)

    with pytest.raises(ValueError, match="invented"):
        pay_above(conn, item_id, 120)

    assert everything(admin, item_id) == before


@pytest.mark.parametrize(
    "direction, amount",
    [("held", 120), ("advance", 120), ("owe", 100), ("owe", 80)],
    ids=["held", "advance", "equal", "below"],
)
def test_only_a_debt_paid_above_its_balance_is_raised(conn, admin, direction, amount):
    item_id = money(conn, direction)
    record(conn, item_id, amount=100)
    before = everything(admin, item_id)

    with pytest.raises(ValueError):
        pay_above(conn, item_id, amount)

    assert everything(admin, item_id) == before


def test_a_debt_with_no_live_principal_is_not_raised(conn, admin):
    item_id = money(conn)
    first = record(conn, item_id, amount=100)
    ledger.reverse(conn, USER_A, first.entry_id, LATER, "reversed:1")

    with pytest.raises(ValueError):
        pay_above(conn, item_id, 20)


def test_another_users_item_is_not_paid_above(conn):
    item_id = money(conn)
    record(conn, item_id, amount=100)

    with pytest.raises(NotFound):
        pay_above(conn, item_id, 120, user_id=USER_B)


@pytest.mark.parametrize("payment_key", ["a", "z"])
def test_entries_of_one_instant_are_in_the_order_they_apply(conn, payment_key):
    item_id = money(conn)
    record(conn, item_id)
    # A payment above the balance: the raise and the payment share their instant.
    with as_user(conn, USER_A):
        ledger.pay_above_in(conn, USER_A, item_id, LATER, Decimal(600), payment_key)

    listed = [entry.entry_type for entry in ledger.history(conn, USER_A, item_id)]

    assert listed == ["principal", "adjustment_up", "repayment"]
