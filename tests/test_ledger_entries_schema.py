"""`record_entry` and `reverse_entry`, called as `app` (spec-ledger.md sections 3, 4 and 9)."""

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal

import psycopg
import pytest

from conftest import USER_A, USER_B, connect
from seed import AT, row_id

# ITEM has the seeded advance and its principal of 100; OTHER gets the money each test needs.
ITEM, OTHER = row_id(USER_A, "item"), row_id(USER_A, "other item")
SEEDED = row_id(USER_A, "ledger_entry")
DAY = date(2026, 1, 2)
LATER = AT + timedelta(days=1)


def app_as(database, user_id):
    conn = connect(database, "app")
    if user_id:
        conn.execute("SELECT set_config('app.user_id', %s, false)", [str(user_id)])
    return conn


@pytest.fixture
def app(seeded_database):
    with app_as(seeded_database, USER_A) as conn:
        yield conn


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        yield conn


def money(conn, direction="owe", item_id=OTHER, currency="PEN"):
    conn.execute("SELECT set_money(%s, %s, %s, %s, NULL)", [item_id, uuid.uuid4(), direction, currency])


def record(conn, entry_type="principal", amount="500", item_id=OTHER, key=None, **override):
    values = {
        "item_id": item_id,
        "entry_id": uuid.uuid4(),
        "completion_id": uuid.uuid4(),
        "entry_type": entry_type,
        "amount": None if amount is None else Decimal(amount),
        "currency": "PEN",
        "occurred_on": DAY,
        "request_key": key or str(uuid.uuid4()),
        "at": LATER,
        "occurrence_on": None,
        **override,
    }
    query = "SELECT record_entry(%s, %s, %s, %s, %s::numeric, %s, %s, %s, %s, %s)"
    return conn.execute(query, list(values.values())).fetchone()[0]


def reverse(conn, entry_id, key=None, **override):
    values = {
        "entry_id": entry_id,
        "reversal_id": uuid.uuid4(),
        "request_key": key or str(uuid.uuid4()),
        "occurred_on": DAY,
        "at": LATER,
        **override,
    }
    return conn.execute("SELECT reverse_entry(%s, %s, %s, %s, %s)", list(values.values())).fetchone()[0]


def left(admin, item_id=OTHER):
    query = "SELECT outstanding, missing FROM item_balance WHERE item_id = %s"
    return admin.execute(query, [item_id]).fetchone()


def state(admin, item_id=OTHER):
    return admin.execute("SELECT state FROM item WHERE id = %s", [item_id]).fetchone()[0]


def completions(admin, item_id=OTHER):
    query = (
        "SELECT request_key, done_on, undone_at IS NOT NULL FROM completion WHERE item_id = %s"
        " AND request_key <> 'test' ORDER BY recorded_at, request_key"
    )
    return admin.execute(query, [item_id]).fetchall()


def entries(admin, item_id=OTHER):
    return admin.execute("SELECT count(*) FROM ledger_entry WHERE item_id = %s", [item_id]).fetchone()[0]


def refused(code, call, *args, **kwargs):
    with pytest.raises(psycopg.Error) as error:
        call(*args, **kwargs)
    assert error.value.sqlstate == code, error.value
    return error.value


@pytest.fixture
def debt(app):
    """OTHER owes 500 and 200 and 100 are paid: 200 left."""
    money(app)
    return [record(app), record(app, "repayment", "200"), record(app, "repayment", "100")]


@pytest.fixture
def settled(app, debt):
    """The same debt paid in full, by the entry returned."""
    return record(app, "repayment", "200", key="last")


@pytest.mark.parametrize("direction", ["owe", "owed"])
def test_a_debt_closes_when_the_balance_reaches_zero(app, admin, direction):
    money(app, direction)
    record(app)
    record(app, "repayment", "200")
    record(app, "repayment", "100")
    assert (left(admin), state(admin)) == ((200, False), "open")

    record(app, "repayment", "200", key="last", occurred_on=date(2026, 1, 1))

    assert (left(admin), state(admin)) == ((0, False), "done")
    assert completions(admin) == [("ledger:last", date(2026, 1, 1), False)]


@pytest.mark.parametrize("entry_type", ["write_off", "adjustment_down"])
def test_any_entry_that_leaves_zero_closes(app, admin, entry_type):
    money(app)
    record(app)

    record(app, entry_type)

    assert state(admin) == "done"


def test_the_settling_payment_sent_again_is_the_same_entry(app, admin, debt):
    first = record(app, "repayment", "200", key="last")

    assert record(app, "repayment", "200", key="last") == first
    assert entries(admin) == 4
    assert completions(admin) == [("ledger:last", DAY, False)]


def test_a_payment_above_the_balance_is_refused(app, admin, debt):
    error = refused("LG001", record, app, "repayment", "200.01")

    assert "200" not in str(error) and not error.diag.message_detail
    assert left(admin) == (200, False)


def at_once(seeded_database, app, admin, first_call, second_call):
    """`second_call` starts while the first transaction holds the item, and must wait for it."""
    waiting = "SELECT count(*) FROM pg_locks WHERE NOT granted"
    with app_as(seeded_database, USER_A) as second:
        with ThreadPoolExecutor() as pool:
            with app.transaction():
                first = first_call(app)
                other = pool.submit(second_call, second)
                deadline = time.monotonic() + 10
                while not admin.execute(waiting).fetchone()[0]:
                    assert time.monotonic() < deadline and not other.done(), "the second did not wait"
                    time.sleep(0.01)
            return first, other


def test_two_payments_at_once_cannot_overpay(seeded_database, app, admin):
    money(app)
    record(app)

    def pay(conn):
        return record(conn, "repayment", "300")

    _, other = at_once(seeded_database, app, admin, pay, pay)

    with pytest.raises(psycopg.Error) as error:
        other.result(timeout=10)
    assert error.value.sqlstate == "LG001"
    assert left(admin) == (200, False)


def test_the_same_settling_key_twice_at_once_is_one_entry(seeded_database, app, admin):
    money(app)
    record(app)

    def pay(conn):
        return record(conn, "repayment", "500", key="last")

    first, other = at_once(seeded_database, app, admin, pay, pay)

    assert other.result(timeout=10) == first
    assert entries(admin) == 2
    assert completions(admin) == [("ledger:last", DAY, False)]


def test_another_currency_is_refused(app, admin, debt):
    refused("LG007", record, app, "repayment", "10", currency="USD")

    assert left(admin) == (200, False)


@pytest.mark.parametrize("call", [record, lambda conn: reverse(conn, SEEDED)], ids=["record", "reverse"])
def test_repeatable_read_is_refused(app, call):
    app.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
    with app.transaction():
        refused("LG005", call, app)


def test_reversing_the_settling_payment_reopens(app, admin, settled):
    reverse(app, settled)

    assert (left(admin), state(admin)) == ((200, False), "open")
    assert completions(admin) == [("ledger:last", DAY, True)]


def test_reversing_an_earlier_payment_reopens_a_settled_item(app, admin, debt, settled):
    reverse(app, debt[1])

    assert (left(admin), state(admin)) == ((200, False), "open")


def test_an_adjustment_up_reopens_a_settled_item_and_it_settles_again(app, admin, settled):
    record(app, "adjustment_up", "10")
    assert state(admin) == "open"

    record(app, "repayment", "10", key="again")

    assert state(admin) == "done"
    assert completions(admin) == [("ledger:again", DAY, False), ("ledger:last", DAY, True)]


def test_reversing_the_only_principal_leaves_the_amount_missing(app, admin):
    money(app)
    principal = record(app)

    reverse(app, principal)

    assert (left(admin), state(admin)) == ((0, True), "open")


@pytest.mark.parametrize("user_id", [USER_B, None], ids=["another user", "no user"])
def test_another_user_neither_records_nor_reverses(seeded_database, admin, user_id):
    with app_as(seeded_database, user_id) as app:
        assert record(app, item_id=ITEM) is None
        assert reverse(app, SEEDED) is None

    assert entries(admin, ITEM) == 1


def test_held_money_returned_in_full_stays_open(app, admin):
    money(app, "held")
    record(app)

    record(app, "repayment")
    assert state(admin) == "open"
    record(app, amount="80")

    assert (left(admin), state(admin)) == ((80, False), "open")


def test_an_advance_never_closes(app, admin):
    record(app, "repayment", "100", item_id=ITEM)

    assert (left(admin, ITEM), state(admin, ITEM)) == ((0, False), "open")
    assert completions(admin, ITEM) == []


@pytest.mark.parametrize(
    "direction, entry_type",
    [
        (direction, entry_type)
        for direction in ("held", "advance")
        for entry_type in ("adjustment_up", "adjustment_down", "write_off", "occurrence_payment")
    ]
    + [(d, t) for d in ("owe", "owed") for t in ("occurrence_payment", "reversal", "gift")],
)
def test_a_type_the_direction_does_not_allow(app, admin, direction, entry_type):
    money(app, direction)
    record(app)

    refused("LG009", record, app, entry_type, "1")

    assert entries(admin) == 1


def test_an_item_without_money_takes_no_entry(app, admin):
    refused("LG009", record, app)

    assert entries(admin) == 0


@pytest.mark.parametrize(
    "call", [lambda conn: record(conn, item_id=ITEM), lambda conn: reverse(conn, SEEDED)], ids=["record", "reverse"]
)
def test_a_dropped_item_takes_no_entry(app, call):
    assert app.execute("SELECT drop_item(%s, %s)", [ITEM, AT]).fetchone()[0]

    refused("LG010", call, app)


def test_a_reversal_is_not_reversed_and_an_entry_only_once(app, debt):
    reversal = reverse(app, debt[1])

    refused("LG006", reverse, app, reversal)
    refused("LG006", reverse, app, debt[1])


def test_a_reversal_sent_again_is_the_same_entry(app, admin, settled):
    first = reverse(app, settled, key="undo")

    assert reverse(app, settled, key="undo") == first
    assert entries(admin) == 5


@pytest.mark.parametrize("closed_as", ["done", "dropped"])
def test_an_item_closed_by_hand_is_left_alone(app, admin, closed_as):
    money(app)
    if closed_as == "done":
        params = [OTHER, uuid.uuid4(), "hand", DAY, AT]
        assert app.execute("SELECT complete_item(%s, %s, %s, %s, %s, NULL)", params).fetchone()[0]
        record(app, "adjustment_up", "10")
        record(app, "repayment", "10")
        record(app, "adjustment_up", "10")
        assert completions(admin) == [("hand", DAY, False)]
    else:
        assert app.execute("SELECT drop_item(%s, %s)", [OTHER, AT]).fetchone()[0]

    assert state(admin) == closed_as


def test_a_payment_with_no_principal_does_not_close(app, admin):
    money(app)
    record(app, "adjustment_up", "10")

    record(app, "repayment", "10")

    assert (left(admin), state(admin)) == ((0, False), "open")


def test_a_reversal_that_leaves_zero_does_not_close(app, admin):
    money(app)
    record(app)
    record(app, "repayment", "500", key="last")
    extra = record(app, "adjustment_up", "10")

    reverse(app, extra)

    assert (left(admin), state(admin)) == ((0, False), "open")


def test_a_principal_that_has_payments_is_not_reversed(app, admin, debt):
    refused("LG001", reverse, app, debt[0])

    assert left(admin) == (200, False)


@pytest.mark.parametrize(
    "call",
    [
        lambda conn: record(conn, "principal", "100", key="test"),  # on another item
        lambda conn: record(conn, "principal", "101", item_id=ITEM, key="test"),
        lambda conn: record(conn, "repayment", "100", item_id=ITEM, key="test"),
        lambda conn: reverse(conn, SEEDED, key="test"),
    ],
    ids=["another item", "another amount", "another type", "a reversal"],
)
def test_a_key_used_for_something_else_raises(app, admin, call):
    money(app)

    refused("23505", call, app)

    assert (entries(admin), entries(admin, ITEM)) == (0, 1)


@pytest.mark.parametrize(
    "amount", [None, "NaN", "Infinity", "-Infinity", "0", "-7", "7.001", "700000000000000"], ids=str
)
def test_a_bad_amount_is_refused(app, admin, amount):
    money(app)

    error = refused("LG013", record, app, amount=amount)

    assert "7" not in str(error) and not error.diag.message_detail
    assert entries(admin) == 0


@pytest.mark.parametrize(
    "name", ["entry_id", "completion_id", "entry_type", "currency", "occurred_on", "request_key", "at"]
)
def test_a_null_value_of_an_entry_prints_no_row(app, admin, name):
    money(app)

    error = refused("22004", record, app, amount="777", **{name: None})

    assert "777" not in str(error) and not error.diag.message_detail
    assert entries(admin) == 0


@pytest.mark.parametrize("name", ["reversal_id", "request_key", "occurred_on", "at"])
def test_a_null_value_of_a_reversal_prints_no_row(app, admin, name):
    error = refused("22004", reverse, app, SEEDED, **{name: None})

    assert not error.diag.message_detail
    assert entries(admin, ITEM) == 1


def test_a_reversal_waits_for_a_payment_and_cannot_overdraw(seeded_database, app, admin):
    money(app)
    principal = record(app)

    _, other = at_once(
        seeded_database, app, admin, lambda c: record(c, "repayment", "300"), lambda c: reverse(c, principal)
    )

    with pytest.raises(psycopg.Error) as error:
        other.result(timeout=10)
    assert error.value.sqlstate == "LG001"
    assert left(admin) == (200, False)


@pytest.mark.parametrize(
    "values",
    [
        {"occurred_on": "infinity"},
        {"occurred_on": "-infinity"},
        {"occurred_on": date(9999, 1, 1)},
        {"at": "infinity"},
        {"at": "20000-01-01 00:00Z"},
    ],
    ids=str,
)
@pytest.mark.parametrize("write", ["record", "reverse"])
def test_a_day_or_instant_python_cannot_read_is_refused(app, write, values):
    if write == "record":
        refused("22023", record, app, item_id=ITEM, **values)
    else:
        refused("22023", reverse, app, SEEDED, **values)


@pytest.mark.parametrize("write", ["record", "reverse"])
def test_the_day_may_be_one_ahead_of_utc(app, write):
    """Zones east of UTC are already on the next day."""

    def call(occurred_on):
        if write == "record":
            return record(app, item_id=ITEM, occurred_on=occurred_on)
        return reverse(app, SEEDED, occurred_on=occurred_on)

    today = LATER.date()

    refused("22023", call, today + timedelta(days=2))
    assert call(today + timedelta(days=1))
