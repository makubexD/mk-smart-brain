"""The ledger tables, their constraints and the balance view (spec-ledger.md sections 2 and 3)."""

import uuid
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from conftest import USER_A, USER_B, connect
from seed import AT, row_id

ITEM, OTHER = row_id(USER_A, "item"), row_id(USER_A, "other item")
SEEDED = row_id(USER_A, "ledger_entry")  # a principal of 100 on ITEM, key 'test'
DAY = date(2026, 1, 2)


def act_as(conn, user_id):
    conn.execute("SELECT set_config('app.user_id', %s, false)", [str(user_id)])


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        yield conn


def money(conn, item_id=OTHER, user_id=USER_A, direction="owe", currency="PEN", agreed=None, usual=None):
    conn.execute(
        "INSERT INTO money (id, user_id, item_id, direction, currency, agreed_total, usual_amount)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s)",
        [uuid.uuid4(), user_id, item_id, direction, currency, agreed, usual],
    )


def entry(conn, entry_type="principal", amount="10", item_id=ITEM, reverses=None, key=None, **override):
    values = {
        "id": uuid.uuid4(),
        "user_id": USER_A,
        "item_id": item_id,
        "entry_type": entry_type,
        "amount": None if amount is None else Decimal(amount),
        "currency": "PEN",
        "occurred_on": DAY,
        "recorded_at": AT,
        "reverses_entry_id": reverses,
        "request_key": key or str(uuid.uuid4()),
        **override,
    }
    columns, marks = ", ".join(values), ", ".join(["%s"] * len(values))
    conn.execute(f"INSERT INTO ledger_entry ({columns}) VALUES ({marks})", list(values.values()))
    return values["id"]


def balance(conn, item_id=ITEM):
    query = "SELECT direction, currency, outstanding, missing FROM item_balance WHERE user_id = %s AND item_id = %s"
    return conn.execute(query, [USER_A, item_id]).fetchone()


@pytest.mark.parametrize(
    "query",
    [
        "INSERT INTO money DEFAULT VALUES",
        "UPDATE money SET currency = 'USD'",
        "DELETE FROM money",
        "TRUNCATE money",
        "INSERT INTO ledger_entry DEFAULT VALUES",
        "UPDATE ledger_entry SET amount = 1",
        "DELETE FROM ledger_entry",
        "TRUNCATE ledger_entry",
    ],
)
def test_app_writes_neither_table(seeded_database, query):
    with connect(seeded_database, "app") as app:
        act_as(app, USER_A)
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"):
            app.execute(query)


@pytest.mark.parametrize(
    "query", ["UPDATE ledger_entry SET amount = 1", "DELETE FROM ledger_entry", "TRUNCATE ledger_entry"]
)
@pytest.mark.parametrize("role", ["owner", "superuser"])
def test_an_entry_is_never_changed(seeded_database, role, query):
    if role == "owner":
        conn = connect(seeded_database, "owner")
        act_as(conn, USER_A)  # so row security shows the rows
    else:
        conn = psycopg.connect(seeded_database, autocommit=True)
    with conn, pytest.raises(psycopg.Error) as error:
        conn.execute(query)
    assert error.value.sqlstate == "LG008"


@pytest.mark.parametrize(
    "fields",
    [
        {"item_id": ITEM},  # a second record
        {"item_id": uuid.uuid4()},
        {"item_id": row_id(USER_B, "other item")},
        {"direction": "lent"},
        {"currency": "pen"},
        {"currency": "PENS"},
        {"currency": None},
        {"direction": "advance", "agreed": Decimal("0")},
        {"direction": "advance", "agreed": Decimal("NaN")},
        {"direction": "owe", "agreed": Decimal("10")},
        {"usual": Decimal("0")},
        {"usual": Decimal("NaN")},
    ],
)
def test_a_bad_money_record_is_refused(admin, fields):
    with pytest.raises(psycopg.IntegrityError):
        money(admin, **fields)


def test_a_good_money_record_is_accepted(admin):
    money(admin, direction="advance", agreed=Decimal("10"), usual=Decimal("5"))


@pytest.mark.parametrize(
    "fields",
    [
        {"item_id": OTHER},  # no money record
        {"user_id": USER_B},
        {"entry_type": "gift"},
        {"entry_type": None},
        {"amount": "0"},
        {"amount": "-1"},
        {"amount": "NaN"},
        {"amount": None},
        {"currency": "pen"},
        {"occurred_on": None},
        {"recorded_at": None},
        {"request_key": None},
        {"key": "test"},
        {"entry_type": "reversal"},  # reverses nothing
        {"reverses": SEEDED},  # not a reversal
        {"entry_type": "reversal", "reverses": uuid.uuid4()},
    ],
)
def test_a_bad_entry_is_refused(admin, fields):
    with pytest.raises(psycopg.IntegrityError):
        entry(admin, **fields)


def test_an_entry_is_reversed_at_most_once(admin):
    entry(admin, "reversal", "100", reverses=SEEDED)

    with pytest.raises(psycopg.errors.UniqueViolation):
        entry(admin, "reversal", "100", reverses=SEEDED)


def test_a_reversal_is_of_an_entry_of_the_same_item(admin):
    money(admin)

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        entry(admin, "reversal", "100", item_id=OTHER, reverses=SEEDED)


def test_the_balance_of_an_item_with_no_entry_is_missing(admin):
    money(admin, direction="owed", currency="USD")

    assert balance(admin, OTHER) == ("owed", "USD", 0, True)


@pytest.mark.parametrize(
    "entry_type, outstanding",
    [
        ("principal", 110),
        ("repayment", 90),
        ("adjustment_up", 110),
        ("adjustment_down", 90),
        ("write_off", 90),
        ("occurrence_payment", 100),
    ],
)
def test_the_balance_counts_each_type(admin, entry_type, outstanding):
    entry(admin, entry_type)

    assert balance(admin) == ("advance", "PEN", outstanding, False)


def test_a_reversed_entry_does_not_count(admin):
    paid = entry(admin, "repayment", "30")
    entry(admin, "reversal", "30", reverses=paid)

    assert balance(admin) == ("advance", "PEN", 100, False)

    entry(admin, "reversal", "100", reverses=SEEDED)

    assert balance(admin) == ("advance", "PEN", 0, True)
