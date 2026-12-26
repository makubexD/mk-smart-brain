"""`set_money`, `remove_money` and the counterparty trigger, called as `app` (spec-ledger.md sections 3 and 4)."""

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import psycopg
import pytest

from conftest import USER_A, USER_B, connect
from seed import AT, row_id

# ITEM has the seeded money record (an advance with one live principal); OTHER has none.
ITEM, OTHER = row_id(USER_A, "item"), row_id(USER_A, "other item")
ANA = row_id(USER_A, "person")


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


def set_money(conn, item_id=OTHER, direction="owe", currency="PEN", agreed=None, money_id=None):
    params = [item_id, money_id or uuid.uuid4(), direction, currency, agreed]
    return conn.execute("SELECT set_money(%s, %s, %s, %s, %s::numeric)", params).fetchone()[0]


def remove_money(conn, item_id=OTHER):
    return conn.execute("SELECT remove_money(%s)", [item_id]).fetchone()[0]


def new_item(admin):
    item_id = uuid.uuid4()
    admin.execute(
        "INSERT INTO item (id, user_id, title, created_at, updated_at) VALUES (%s, %s, 'Pagar', %s, %s)",
        [item_id, USER_A, AT, AT],
    )
    return item_id


def new_person(admin):
    person_id = uuid.uuid4()
    admin.execute("INSERT INTO person (id, user_id, name) VALUES (%s, %s, 'Luis')", [person_id, USER_A])
    return person_id


def add_counterparty(conn, item_id=OTHER, person_id=ANA):
    conn.execute(
        "INSERT INTO item_person (id, user_id, item_id, person_id, role) VALUES (%s, %s, %s, %s, 'counterparty')"
        " ON CONFLICT DO NOTHING",
        [uuid.uuid4(), USER_A, item_id, person_id],
    )


def records(admin):
    query = "SELECT item_id, direction, currency, agreed_total FROM money WHERE user_id = %s ORDER BY item_id"
    return admin.execute(query, [USER_A]).fetchall()


def record(admin, item_id=OTHER):
    query = "SELECT direction, currency, agreed_total FROM money WHERE item_id = %s"
    return admin.execute(query, [item_id]).fetchone()


def refused(code, call, *args, **kwargs):
    with pytest.raises(psycopg.Error) as error:
        call(*args, **kwargs)
    assert error.value.sqlstate == code, error.value
    return error.value


def test_a_record_is_added_changed_and_removed(app, admin):
    money_id = uuid.uuid4()

    assert set_money(app, money_id=money_id) == money_id
    assert record(admin) == ("owe", "PEN", None)

    # The record keeps its id; every field is set.
    assert set_money(app, direction="advance", currency="USD", agreed=Decimal("80")) == money_id
    assert record(admin) == ("advance", "USD", 80)
    assert set_money(app, direction="advance", currency="USD") == money_id
    assert record(admin) == ("advance", "USD", None)

    assert remove_money(app) is True
    assert record(admin) is None
    assert remove_money(app) is False


@pytest.mark.parametrize("direction, currency", [("owe", "PEN"), ("advance", "USD")])
def test_direction_and_currency_do_not_change_under_a_live_entry(app, admin, direction, currency):
    refused("LG011", set_money, app, ITEM, direction, currency)

    assert record(admin, ITEM) == ("advance", "PEN", None)


def test_the_agreed_total_changes_with_entries(app, admin):
    set_money(app, ITEM, "advance", "PEN", Decimal("250.50"))

    assert record(admin, ITEM) == ("advance", "PEN", Decimal("250.50"))


def reverse_seeded(admin):
    admin.execute(
        "INSERT INTO ledger_entry (id, user_id, item_id, entry_type, amount, currency, occurred_on, recorded_at,"
        " reverses_entry_id, request_key) VALUES (%s, %s, %s, 'reversal', 100, 'PEN', '2026-01-02', %s, %s, 'undo')",
        [uuid.uuid4(), USER_A, ITEM, AT, row_id(USER_A, "ledger_entry")],
    )


def test_with_only_reversed_entries_the_record_changes_but_stays(app, admin):
    reverse_seeded(admin)

    set_money(app, ITEM, "owe", "USD")
    refused("LG011", remove_money, app, ITEM)

    assert record(admin, ITEM) == ("owe", "USD", None)


def test_a_record_with_entries_is_not_removed(app, admin):
    refused("LG011", remove_money, app, ITEM)

    assert record(admin, ITEM)


@pytest.mark.parametrize("user_id", [USER_B, None], ids=["another user", "no user"])
def test_an_item_that_cannot_be_seen_is_left_alone(seeded_database, admin, user_id):
    before = records(admin)

    with app_as(seeded_database, user_id) as app:
        assert set_money(app) is None
        assert set_money(app, ITEM, "advance", "PEN", Decimal("9")) is None
        assert remove_money(app, ITEM) is None

    assert records(admin) == before


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "-Infinity", "0", "-1", "0.001", "100000000000000"], ids=str)
def test_a_bad_agreed_total_is_refused(app, admin, amount):
    error = refused("LG013", set_money, app, OTHER, "advance", "PEN", Decimal(amount))

    assert not error.diag.message_detail
    assert record(admin) is None


def test_the_largest_agreed_total_is_accepted(app, admin):
    set_money(app, direction="advance", agreed=Decimal("99999999999999.99"))

    assert record(admin)[2] == Decimal("99999999999999.99")


@pytest.mark.parametrize(
    "fields, code",
    [
        ({"direction": "owe", "agreed": Decimal("77")}, "LG013"),
        ({"direction": "lent", "agreed": Decimal("77")}, "22023"),
        ({"currency": "pen", "direction": "advance", "agreed": Decimal("77")}, "22023"),
        ({"direction": None}, "22004"),
        ({"currency": None}, "22004"),
    ],
)
def test_a_bad_argument_is_refused_without_printing_a_row(app, admin, fields, code):
    error = refused(code, set_money, app, **fields)

    assert not error.diag.message_detail and "77" not in str(error)
    assert record(admin) is None


def test_a_second_counterparty_is_refused_after_the_money(app, admin):
    set_money(app)
    add_counterparty(app)

    refused("LG012", add_counterparty, app, OTHER, new_person(admin))


def test_two_counterparties_refuse_the_money(app, admin):
    add_counterparty(app)
    add_counterparty(app, person_id=new_person(admin))

    refused("LG012", set_money, app)

    assert record(admin) is None


def test_the_trigger_holds_for_the_superuser(app, admin):
    set_money(app)
    add_counterparty(admin)

    refused("LG012", add_counterparty, admin, OTHER, new_person(admin))


@pytest.mark.parametrize("direction", ["owe", "held"])
def test_the_same_counterparty_again_changes_nothing(app, admin, direction):
    set_money(app, direction=direction)
    add_counterparty(app)

    add_counterparty(app)

    query = "SELECT count(*) FROM item_person WHERE item_id = %s AND role = 'counterparty'"
    assert admin.execute(query, [OTHER]).fetchone()[0] == 1


@pytest.fixture
def held(app, admin):
    """An open `held` item of Ana in soles."""
    item_id = new_item(admin)
    set_money(app, item_id, "held")
    add_counterparty(app, item_id)
    return item_id


def test_a_second_open_held_item_is_refused_by_set_money(app, admin, held):
    add_counterparty(app)

    error = refused("LG004", set_money, app, OTHER, "held")

    assert error.diag.message_detail == str(held)
    assert record(admin) is None


def test_a_second_open_held_item_is_refused_by_adding_the_person(app, held):
    set_money(app, direction="held")

    error = refused("LG004", add_counterparty, app)

    assert error.diag.message_detail == str(held)


def test_a_change_to_the_currency_of_another_held_item_is_refused(app, held):
    set_money(app, direction="held", currency="USD")
    add_counterparty(app)

    refused("LG004", set_money, app, OTHER, "held", "PEN")


@pytest.mark.parametrize("case", ["another currency", "another person", "no person", "the first is done", "owe"])
def test_another_held_item_is_accepted(app, admin, held, case):
    if case == "the first is done":
        admin.execute("UPDATE item SET state = 'done', closed_at = %s WHERE id = %s", [AT, held])
    set_money(
        app, direction="owe" if case == "owe" else "held", currency="USD" if case == "another currency" else "PEN"
    )

    if case != "no person":
        add_counterparty(app, person_id=new_person(admin) if case == "another person" else ANA)

    assert record(admin)


def test_a_held_item_is_set_again(app, held):
    assert set_money(app, held, "held")


def test_two_held_items_at_once_for_one_pair(seeded_database, app, admin):
    second_item = new_item(admin)
    add_counterparty(app)
    add_counterparty(app, second_item)
    waiting = "SELECT count(*) FROM pg_locks WHERE NOT granted"
    with app_as(seeded_database, USER_A) as second:
        with ThreadPoolExecutor() as pool:
            with app.transaction():
                set_money(app, direction="held")
                other = pool.submit(set_money, second, second_item, "held")
                deadline = time.monotonic() + 10
                while not admin.execute(waiting).fetchone()[0]:
                    assert time.monotonic() < deadline and not other.done(), "the second did not wait"
                    time.sleep(0.01)
            with pytest.raises(psycopg.Error) as error:
                other.result(timeout=10)
    assert error.value.sqlstate == "LG004"
    assert record(admin, second_item) is None


@pytest.mark.parametrize("call", [set_money, remove_money, add_counterparty])
def test_repeatable_read_is_refused(app, call):
    app.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
    with app.transaction():
        refused("LG005", call, app)


def set_usual_amount(conn, item_id=OTHER, amount=Decimal("50")):
    return conn.execute("SELECT set_usual_amount(%s, %s::numeric)", [item_id, amount]).fetchone()[0]


def usual_amounts(admin):
    query = "SELECT item_id, usual_amount FROM money ORDER BY item_id"
    return admin.execute(query).fetchall()


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "0", "-7777", "7.777", "100000000000000"])
def test_the_database_refuses_a_bad_usual_amount(app, admin, amount):
    set_money(app)

    error = refused("LG013", set_usual_amount, app, OTHER, Decimal(amount))

    assert "777" not in str(error)


def test_the_database_refuses_a_usual_amount_without_a_record(app):
    refused("LG015", set_usual_amount, app)


def test_the_database_refuses_a_usual_amount_on_a_one_off(app):
    set_money(app)

    refused("LG016", set_usual_amount, app)


def test_app_does_not_update_the_usual_amount_itself(app):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app.execute("UPDATE money SET usual_amount = 5")


@pytest.mark.parametrize("user_id", [USER_B, None], ids=["another user", "no user"])
def test_the_usual_amount_of_an_item_that_cannot_be_seen_is_left_alone(seeded_database, admin, user_id):
    before = usual_amounts(admin)

    with app_as(seeded_database, user_id) as app:
        assert set_usual_amount(app, ITEM, None) is None

    assert usual_amounts(admin) == before


def test_a_usual_amount_needs_read_committed(app):
    app.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
    with app.transaction():
        refused("LG005", set_usual_amount, app)
