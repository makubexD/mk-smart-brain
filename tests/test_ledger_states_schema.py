"""`complete_item` and `reopen_item` on items with money (spec-ledger.md sections 4 and 6).

Entries are written by the superuser: the functions that write them have their own tests.
"""

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from conftest import USER_A, connect
from seed import AT, row_id

# ITEM has the seeded advance and its principal of 100; OTHER gets the money each test needs.
ITEM, OTHER = row_id(USER_A, "item"), row_id(USER_A, "other item")
ANA = row_id(USER_A, "person")
DAY = date(2026, 1, 2)


def app_as(database):
    conn = connect(database, "app")
    conn.execute("SELECT set_config('app.user_id', %s, false)", [str(USER_A)])
    return conn


@pytest.fixture
def app(seeded_database):
    with app_as(seeded_database) as conn:
        yield conn


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        # The definer functions run as `owner`, whom row security limits to this user.
        conn.execute("SELECT set_config('app.user_id', %s, false)", [str(USER_A)])
        yield conn


def money(admin, direction, item_id=OTHER, currency="PEN", person=None):
    admin.execute(
        "INSERT INTO money (id, user_id, item_id, direction, currency) VALUES (%s, %s, %s, %s, %s)",
        [uuid.uuid4(), USER_A, item_id, direction, currency],
    )
    if person:
        counterparty(admin, item_id, person)


def counterparty(admin, item_id, person=ANA):
    admin.execute(
        "INSERT INTO item_person (id, user_id, item_id, person_id, role) VALUES (%s, %s, %s, %s, 'counterparty')",
        [uuid.uuid4(), USER_A, item_id, person],
    )


def entry(admin, entry_type, amount, item_id=OTHER, key=None):
    """Writes the entry and returns its request key."""
    key = key or str(uuid.uuid4())
    admin.execute(
        "INSERT INTO ledger_entry (id, user_id, item_id, entry_type, amount, currency, occurred_on, recorded_at,"
        " request_key) VALUES (%s, %s, %s, %s, %s, 'PEN', %s, %s, %s)",
        [uuid.uuid4(), USER_A, item_id, entry_type, Decimal(amount), DAY, AT, key],
    )
    return key


def new_item(admin):
    item_id = uuid.uuid4()
    admin.execute(
        "INSERT INTO item (id, user_id, title, created_at, updated_at) VALUES (%s, %s, 'Guardar', %s, %s)",
        [item_id, USER_A, AT, AT],
    )
    return item_id


def complete(conn, item_id=OTHER, key="k1", function="complete_item"):
    params = [item_id, uuid.uuid4(), key, DAY, AT]
    return conn.execute(f"SELECT {function}(%s, %s, %s, %s, %s, NULL)", params).fetchone()[0]


def settled_by(admin, entry_key, item_id=OTHER):
    """The completion an entry causes."""
    return complete(admin, item_id, "ledger:" + entry_key, "complete_item_unchecked")


def reopen(conn, completion_id=None, item_id=OTHER):
    return conn.execute("SELECT reopen_item(%s, %s, %s)", [item_id, completion_id, AT]).fetchone()[0]


def state(admin, item_id=OTHER):
    return admin.execute("SELECT state FROM item WHERE id = %s", [item_id]).fetchone()[0]


def refused(code, call, *args, **kwargs):
    with pytest.raises(psycopg.Error) as error:
        call(*args, **kwargs)
    assert error.value.sqlstate == code, error.value
    return error.value


@pytest.mark.parametrize("direction", ["owe", "owed", "held"])
def test_an_item_with_a_balance_is_not_completed(app, admin, direction):
    money(admin, direction)
    entry(admin, "principal", "100")
    entry(admin, "repayment", "40")

    error = refused("LG002", complete, app)

    assert "60" not in str(error) and not error.diag.message_detail
    assert state(admin) == "open"


def test_an_advance_with_a_balance_is_completed(app, admin):
    assert complete(app, ITEM)


@pytest.mark.parametrize("entries", [[], [("principal", "100"), ("repayment", "100")]], ids=["missing", "zero"])
def test_a_debt_with_nothing_owed_is_completed(app, admin, entries):
    money(admin, "owe")
    for entry_type, amount in entries:
        entry(admin, entry_type, amount)

    assert complete(app)
    assert state(admin) == "done"


def test_a_retried_key_returns_its_completion_after_a_balance_appears(app, admin):
    money(admin, "owe")
    first = complete(app)
    entry(admin, "principal", "5")

    assert complete(app) == first


def test_a_ledger_key_is_refused(app, admin):
    money(admin, "owe")

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        complete(app, key="ledger:x")

    assert state(admin) == "open"


def test_app_cannot_complete_without_the_checks(app):
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"):
        complete(app, function="complete_item_unchecked")


def test_the_completion_of_a_live_settling_entry_is_not_undone(app, admin):
    money(admin, "owe")
    entry(admin, "principal", "100")
    completion_id = settled_by(admin, entry(admin, "repayment", "100"))

    refused("LG003", reopen, app, completion_id)

    assert state(admin) == "done"


def test_an_old_completion_stays_undone_after_the_debt_is_settled_again(app, admin):
    money(admin, "owe")
    entry(admin, "principal", "100")
    first = settled_by(admin, entry(admin, "repayment", "100"))
    entry(admin, "adjustment_up", "10")
    assert reopen(app, first) is True
    settled_by(admin, entry(admin, "repayment", "10"))

    assert reopen(app, first) is False
    assert state(admin) == "done"


def test_a_done_waits_for_an_entry_on_the_item_and_sees_it(seeded_database, app, admin):
    money(admin, "owe")
    waiting = "SELECT count(*) FROM pg_locks WHERE NOT granted"
    with psycopg.connect(seeded_database) as writer, ThreadPoolExecutor() as pool:
        writer.execute("SELECT 1 FROM item WHERE id = %s FOR UPDATE", [OTHER])
        entry(writer, "principal", "100")
        done = pool.submit(complete, app)
        deadline = time.monotonic() + 10
        while not admin.execute(waiting).fetchone()[0]:
            assert time.monotonic() < deadline and not done.done(), "the done did not wait"
            time.sleep(0.01)
        writer.commit()
        with pytest.raises(psycopg.Error) as error:
            done.result(timeout=10)
    assert error.value.sqlstate == "LG002"


@pytest.mark.parametrize("closed_as", ["done", "dropped"])
def test_a_held_item_is_not_reopened_while_another_is_open(app, admin, closed_as):
    money(admin, "held", person=ANA)
    completion_id = None
    if closed_as == "done":
        completion_id = complete(app)
    else:
        assert app.execute("SELECT drop_item(%s, %s)", [OTHER, AT]).fetchone()[0]
    second = new_item(admin)
    money(admin, "held", second, person=ANA)

    error = refused("LG004", reopen, app, completion_id)

    assert error.diag.message_detail == str(second)
    assert state(admin) == closed_as

    admin.execute("UPDATE money SET currency = 'USD' WHERE item_id = %s", [second])
    assert reopen(app, completion_id) is True


@pytest.mark.parametrize("call", [complete, reopen])
def test_repeatable_read_is_refused(app, call):
    app.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
    with app.transaction():
        refused("LG005", call, app)


def test_reopening_without_an_instant_is_refused(seeded_database):
    with connect(seeded_database, "app") as conn:
        conn.execute("SELECT set_config('app.user_id', %s, false)", [str(USER_A)])

        with pytest.raises(psycopg.errors.NullValueNotAllowed):
            conn.execute("SELECT reopen_item(%s, NULL, NULL)", [row_id(USER_A, "item")])
