"""Done, drop and undo on items with money (spec-ledger.md section 4)."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import psycopg
import pytest

from brain import accounts, items, ledger, states, views
from brain.db.session import as_user
from brain.errors import BalanceChanged, HasBalance, HeldOpen, NotFound
from conftest import USER_A, USER_B, connect
from seed import row_id

PERSON = row_id(USER_A, "person")
AT = datetime(2026, 1, 10, 17, 0, tzinfo=UTC)
LATER = AT + timedelta(hours=1)
# For the first entry, so that `history` lists it first.
BEFORE = AT - timedelta(hours=1)


@pytest.fixture
def conn(seeded_database):
    with connect(seeded_database, "app") as conn:
        accounts.set_timezone(conn, USER_A, "America/Lima", AT)
        yield conn


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        yield conn


def money(conn, direction="owe", amount=500, entry_type="principal", **fields):
    """A money item with that balance; with no amount, one with no entry."""
    item_id = items.create(conn, USER_A, AT, "Pagar", **fields).item_id
    ledger.set_money(conn, USER_A, item_id, AT, direction)
    if amount:
        ledger.record(conn, USER_A, item_id, BEFORE, entry_type, amount, f"first {item_id}")
    return item_id


def held(conn, amount=500):
    return money(conn, "held", amount, people=[(PERSON, "counterparty")])


# A debt that its entries close, and two that they do not: held money, and a debt with no principal.
KINDS = {
    "debt": lambda c: money(c),
    "held": held,
    "no principal": lambda c: money(c, entry_type="adjustment_up"),
}


def state(conn, item_id):
    return views.get(conn, USER_A, item_id).item.state


def left(admin, item_id):
    return admin.execute("SELECT outstanding FROM item_balance WHERE item_id = %s", [item_id]).fetchone()[0]


def types(conn, item_id):
    return [e.entry_type for e in ledger.history(conn, USER_A, item_id)]


def completions(admin, item_id):
    query = "SELECT id, undone_at FROM completion WHERE item_id = %s ORDER BY recorded_at, id"
    return admin.execute(query, [item_id]).fetchall()


@pytest.mark.parametrize("kind", KINDS)
def test_done_and_drop_ask_about_a_balance(conn, admin, kind):
    item_id = KINDS[kind](conn)

    for call in (ledger.done, ledger.drop, states.done):
        with pytest.raises(HasBalance) as error:
            call(conn, USER_A, item_id, "k1", AT)
        assert (error.value.left, error.value.currency) == (500, "PEN")

    assert (state(conn, item_id), left(admin, item_id), completions(admin, item_id)) == ("open", 500, [])


@pytest.mark.parametrize(
    "kind, rest, entry_type",
    [
        ("debt", "paid", "repayment"),
        ("debt", "forgive", "write_off"),
        ("held", "paid", "repayment"),
        ("no principal", "paid", "repayment"),
        ("no principal", "forgive", "write_off"),
    ],
)
def test_done_with_the_rest_once_however_often_it_is_sent(conn, admin, kind, rest, entry_type):
    item_id = KINDS[kind](conn)

    first = ledger.done(conn, USER_A, item_id, "k1", AT, rest=rest)
    again = ledger.done(conn, USER_A, item_id, "k1", LATER, rest=rest)

    assert first.new and again == states.Done(first.completion_id, False)
    assert (state(conn, item_id), left(admin, item_id)) == ("done", 0)
    assert types(conn, item_id)[1:] == [entry_type]
    assert completions(admin, item_id) == [(first.completion_id, None)]
    assert ledger.done(conn, USER_A, item_id, "k2", LATER, rest=rest) is None
    assert ledger.done(conn, USER_A, item_id, "k3", LATER, rest="paid") is None


@pytest.mark.parametrize("kind", KINDS)
def test_undo_of_done_with_the_rest_brings_the_balance_back_once(conn, admin, kind):
    item_id = KINDS[kind](conn)
    done = ledger.done(conn, USER_A, item_id, "k1", AT, rest="paid")

    assert ledger.undo_done(conn, USER_A, item_id, done.completion_id, LATER) is True
    assert ledger.undo_done(conn, USER_A, item_id, done.completion_id, LATER) is False

    assert (state(conn, item_id), left(admin, item_id)) == ("open", 500)
    assert types(conn, item_id)[1:] == ["repayment", "reversal"]
    assert completions(admin, item_id) == [(done.completion_id, LATER)]


def test_undo_of_a_settling_payment_removes_it(conn, admin):
    item_id = money(conn)
    paid = ledger.record(conn, USER_A, item_id, AT, "repayment", 500, "last")

    assert ledger.undo_done(conn, USER_A, item_id, paid.completion_id, LATER) is True
    assert ledger.undo_done(conn, USER_A, item_id, paid.completion_id, LATER) is False

    assert (state(conn, item_id), left(admin, item_id)) == ("open", 500)
    assert types(conn, item_id)[1:] == ["repayment", "reversal"]


def test_done_in_the_past_dates_the_entry(conn):
    item_id = money(conn)

    ledger.done(conn, USER_A, item_id, "k1", AT, done_on=date(2026, 1, 3), rest="paid")

    assert ledger.history(conn, USER_A, item_id)[-1].occurred_on == date(2026, 1, 3)
    assert views.get(conn, USER_A, item_id).completions[0].done_on == date(2026, 1, 3)


def test_a_day_after_today_writes_nothing(conn):
    item_id = money(conn)

    with pytest.raises(ValueError):
        ledger.done(conn, USER_A, item_id, "k1", AT, done_on=date(2026, 1, 11), rest="paid")

    assert types(conn, item_id) == ["principal"]


def test_an_advance_is_done_or_dropped_without_asking(conn, admin):
    first, second = money(conn, "advance"), money(conn, "advance")

    assert ledger.done(conn, USER_A, first, "k1", AT).new
    assert ledger.drop(conn, USER_A, second, "k2", AT) == ledger.Dropped("dropped", None)

    assert (left(admin, first), left(admin, second)) == (500, 500)


def test_a_missing_amount_closes_as_any_item(conn):
    item_id = money(conn, amount=None)

    assert ledger.done(conn, USER_A, item_id, "k1", AT).new

    assert (state(conn, item_id), types(conn, item_id)) == ("done", [])


@pytest.mark.parametrize(
    "setup, rest, balance",
    [
        (lambda c: money(c), "later", "later"),
        (lambda c: money(c, amount=None), "paid", "keep"),
        (lambda c: money(c, "advance"), "paid", "keep"),
        (lambda c: money(c, "advance"), "forgive", "forgive"),
        (held, "forgive", "forgive"),
        (lambda c: items.create(c, USER_A, AT, "Llamar").item_id, "paid", "forgive"),
    ],
    ids=["unknown", "no amount", "advance", "advance forgiven", "held forgiven", "no money"],
)
def test_a_choice_that_does_not_apply_writes_nothing(conn, admin, setup, rest, balance):
    item_id = setup(conn)
    entries = admin.execute("SELECT count(*) FROM ledger_entry").fetchone()

    with pytest.raises(ValueError):
        ledger.done(conn, USER_A, item_id, "k1", AT, rest=rest)
    with pytest.raises(ValueError):
        ledger.drop(conn, USER_A, item_id, "k2", AT, balance=balance)

    assert state(conn, item_id) == "open"
    assert admin.execute("SELECT count(*) FROM ledger_entry").fetchone() == entries


@pytest.mark.parametrize("kind", KINDS)
def test_drop_keeping_the_balance_and_back(conn, admin, kind):
    item_id = KINDS[kind](conn)

    assert ledger.drop(conn, USER_A, item_id, "k1", AT, balance="keep") == ledger.Dropped("dropped", None)
    assert ledger.drop(conn, USER_A, item_id, "k2", AT, balance="keep") is None
    assert (state(conn, item_id), left(admin, item_id)) == ("dropped", 500)

    assert ledger.undo_drop(conn, USER_A, item_id, LATER) is True
    assert ledger.undo_drop(conn, USER_A, item_id, LATER) is False
    assert (state(conn, item_id), types(conn, item_id)[1:]) == ("open", [])


def test_a_forgiving_drop_of_a_debt_is_a_done_and_can_be_undone(conn, admin):
    item_id = money(conn)

    first = ledger.drop(conn, USER_A, item_id, "k1", AT, balance="forgive")
    again = ledger.drop(conn, USER_A, item_id, "k1", LATER, balance="forgive")

    assert first == again and first.state == "done" and first.completion_id
    assert (state(conn, item_id), types(conn, item_id)[1:]) == ("done", ["write_off"])

    assert ledger.undo_done(conn, USER_A, item_id, first.completion_id, LATER) is True
    assert (state(conn, item_id), left(admin, item_id)) == ("open", 500)


def test_a_forgiving_drop_that_does_not_close_drops_and_comes_back_whole(conn, admin):
    item_id = money(conn, entry_type="adjustment_up")

    first = ledger.drop(conn, USER_A, item_id, "k1", AT, balance="forgive")
    again = ledger.drop(conn, USER_A, item_id, "k1", LATER, balance="forgive")

    assert first == again == ledger.Dropped("dropped", None)
    assert (state(conn, item_id), left(admin, item_id), types(conn, item_id)[1:]) == ("dropped", 0, ["write_off"])

    assert ledger.undo_drop(conn, USER_A, item_id, LATER) is True
    assert ledger.undo_drop(conn, USER_A, item_id, LATER) is False
    assert (state(conn, item_id), left(admin, item_id)) == ("open", 500)
    assert types(conn, item_id)[1:] == ["write_off", "reversal"]


@pytest.mark.parametrize("kind", ["debt", "no principal"])
def test_an_entry_already_reversed_is_left_alone_by_a_later_undo(conn, admin, kind):
    item_id = KINDS[kind](conn)
    done = ledger.done(conn, USER_A, item_id, "k1", AT, rest="forgive")
    ledger.undo_done(conn, USER_A, item_id, done.completion_id, AT)
    ledger.drop(conn, USER_A, item_id, "k2", AT, balance="keep")

    assert ledger.undo_drop(conn, USER_A, item_id, AT) is True

    assert (left(admin, item_id), sorted(types(conn, item_id)[1:])) == (500, ["reversal", "write_off"])


@pytest.mark.parametrize("kind", ["debt", "no principal"])
@pytest.mark.parametrize("rest", [None, "paid"])
def test_a_drops_key_is_not_a_dones(conn, admin, kind, rest):
    item_id = KINDS[kind](conn)
    ledger.drop(conn, USER_A, item_id, "k1", AT, balance="forgive")

    with pytest.raises(ValueError):
        ledger.done(conn, USER_A, item_id, "k1", LATER, rest=rest)

    assert types(conn, item_id)[1:] == ["write_off"]


@pytest.mark.parametrize("kind, rest", [("debt", "paid"), ("held", "paid"), ("no principal", "forgive")])
def test_a_dones_key_is_not_a_drops(conn, kind, rest):
    item_id = KINDS[kind](conn)
    ledger.done(conn, USER_A, item_id, "k1", AT, rest=rest)

    with pytest.raises(ValueError):
        ledger.drop(conn, USER_A, item_id, "k1", LATER, balance="forgive")


def test_a_late_retry_of_a_plain_done_gets_the_same_completion(conn):
    item_id = money(conn, amount=None)
    first = ledger.done(conn, USER_A, item_id, "k1", AT)
    ledger.record(conn, USER_A, item_id, LATER, "principal", 100, "late")

    assert ledger.done(conn, USER_A, item_id, "k1", LATER) == states.Done(first.completion_id, False)


@pytest.mark.parametrize("rest", [None, "paid"])
def test_a_key_of_another_item_is_refused(conn, admin, rest):
    first, plain, other = money(conn), money(conn, amount=None), money(conn)
    ledger.done(conn, USER_A, first, "k1", AT, rest="paid")
    ledger.done(conn, USER_A, plain, "k2", AT)

    for key in ("k1", "k2"):
        with pytest.raises(ValueError):
            ledger.done(conn, USER_A, other, key, AT, rest=rest)
    with pytest.raises(ValueError):
        ledger.drop(conn, USER_A, other, "k1", AT, balance="forgive")

    assert (state(conn, other), left(admin, other)) == ("open", 500)


@pytest.mark.parametrize("rest", [None, "paid"])
@pytest.mark.parametrize("call", [states.done, ledger.done], ids=["states", "ledger"])
def test_a_ledger_key_is_refused(conn, call, rest):
    item_id = money(conn, amount=None)
    fields = {"rest": rest} if call is ledger.done else {}

    with pytest.raises(ValueError, match="reserved"):
        call(conn, USER_A, item_id, "ledger:x", AT, **fields)


def test_an_item_without_money_passes_straight_to_states(conn):
    item_id = items.create(conn, USER_A, AT, "Llamar").item_id

    done = ledger.done(conn, USER_A, item_id, "k1", AT)
    assert done.new and ledger.done(conn, USER_A, item_id, "k1", AT) == states.Done(done.completion_id, False)
    assert ledger.drop(conn, USER_A, item_id, "k2", AT) is None
    assert ledger.undo_done(conn, USER_A, item_id, done.completion_id, AT) is True
    assert ledger.undo_done(conn, USER_A, item_id, done.completion_id, AT) is False
    assert ledger.drop(conn, USER_A, item_id, "k3", AT) == ledger.Dropped("dropped", None)
    assert ledger.done(conn, USER_A, item_id, "k4", AT) is None
    assert ledger.undo_drop(conn, USER_A, item_id, AT) is True
    assert state(conn, item_id) == "open"


@pytest.mark.parametrize(
    "call",
    [
        lambda c, item: ledger.done(c, USER_A, item, "k1", AT),
        lambda c, item: ledger.drop(c, USER_A, item, "k1", AT),
        lambda c, item: ledger.undo_done(c, USER_A, item, row_id(USER_B, "completion"), AT),
        lambda c, item: ledger.undo_drop(c, USER_A, item, AT),
    ],
    ids=["done", "drop", "undo done", "undo drop"],
)
def test_another_users_item_is_not_found(conn, call):
    with pytest.raises(NotFound):
        call(conn, row_id(USER_B, "item"))


@pytest.mark.parametrize("undo", [states.undo_done, ledger.undo_done], ids=["states", "ledger"])
def test_reopening_held_money_beside_an_open_one_names_it(conn, admin, undo):
    first = held(conn)
    done = ledger.done(conn, USER_A, first, "k1", AT, rest="paid")
    second = held(conn)

    with pytest.raises(HeldOpen) as error:
        undo(conn, USER_A, first, done.completion_id, LATER)

    assert error.value.item_id == second
    assert (state(conn, first), left(admin, first)) == ("done", 0)


@pytest.mark.parametrize("undo", [states.undo_drop, ledger.undo_drop], ids=["states", "ledger"])
def test_undoing_a_drop_of_held_money_beside_an_open_one_names_it(conn, undo):
    first = held(conn)
    ledger.drop(conn, USER_A, first, "k1", AT, balance="keep")
    second = held(conn)

    with pytest.raises(HeldOpen) as error:
        undo(conn, USER_A, first, LATER)

    assert error.value.item_id == second


def test_states_cannot_undo_a_completion_whose_entry_is_live(conn):
    item_id = money(conn)
    paid = ledger.record(conn, USER_A, item_id, AT, "repayment", 500, "last")

    with pytest.raises(ValueError):
        states.undo_done(conn, USER_A, item_id, paid.completion_id, LATER)


def test_a_later_undo_of_a_drop_leaves_an_earlier_forgiving_alone(conn, admin):
    item_id = money(conn)
    ledger.done(conn, USER_A, item_id, "k1", AT, rest="forgive")
    ledger.record(conn, USER_A, item_id, LATER, "adjustment_up", 50, "more")
    ledger.drop(conn, USER_A, item_id, "k2", LATER, balance="keep")

    assert ledger.undo_drop(conn, USER_A, item_id, LATER) is True

    assert (state(conn, item_id), left(admin, item_id)) == ("open", 50)


def test_a_forgiving_drop_with_a_dones_key_is_refused_the_first_time(conn, admin):
    item_id = money(conn, amount=None)
    done = ledger.done(conn, USER_A, item_id, "k1", AT)
    ledger.undo_done(conn, USER_A, item_id, done.completion_id, AT)
    ledger.record(conn, USER_A, item_id, AT, "principal", 100, "late")

    with pytest.raises(ValueError):
        ledger.drop(conn, USER_A, item_id, "k1", AT, balance="forgive")

    assert (state(conn, item_id), left(admin, item_id)) == ("open", 100)


def at_once(seeded_database, conn, admin, first_call, second_call):
    """`second_call` starts while the first transaction holds the item, and must wait for it."""
    waiting = "SELECT count(*) FROM pg_locks WHERE NOT granted"
    with connect(seeded_database, "app") as second, ThreadPoolExecutor() as pool:
        with as_user(conn, USER_A):
            first = first_call(conn)
            other = pool.submit(second_call, second)
            deadline = time.monotonic() + 10
            while not admin.execute(waiting).fetchone()[0]:
                assert time.monotonic() < deadline and not other.done(), "the second did not wait"
                time.sleep(0.01)
        return first, other.result(timeout=10)


def test_done_with_the_rest_twice_at_once_is_one_payment(seeded_database, conn, admin):
    item_id = money(conn)

    first, other = at_once(
        seeded_database,
        conn,
        admin,
        lambda c: ledger.done_in(c, USER_A, item_id, "k1", AT, rest="paid"),
        lambda c: ledger.done(c, USER_A, item_id, "k1", AT, rest="paid"),
    )

    assert other == states.Done(first.completion_id, False)
    assert types(conn, item_id)[1:] == ["repayment"]


def test_done_waits_for_a_payment_and_records_what_is_left(seeded_database, conn, admin):
    item_id = money(conn)

    _, done = at_once(
        seeded_database,
        conn,
        admin,
        lambda c: ledger.record_in(c, USER_A, item_id, AT, "repayment", 100, "part"),
        lambda c: ledger.done(c, USER_A, item_id, "k1", LATER, rest="paid"),
    )

    assert done.new and left(admin, item_id) == 0
    assert [e.amount for e in ledger.history(conn, USER_A, item_id)][1:] == [100, 400]


def revision(conn, item_id):
    with as_user(conn, USER_A):
        return ledger.revision_in(conn, USER_A, item_id)


@pytest.mark.parametrize(
    "operation, choice", [(ledger.done, "paid"), (ledger.done, "forgive"), (ledger.drop, "forgive")]
)
def test_a_rest_of_a_balance_that_changed_is_refused(conn, admin, operation, choice):
    item_id = money(conn)
    seen = revision(conn, item_id)
    ledger.record(conn, USER_A, item_id, AT, "repayment", 100, "tg:part")

    with pytest.raises(BalanceChanged) as error:
        operation(conn, USER_A, item_id, "k1", AT, None, choice, seen=seen) if operation is ledger.done else operation(
            conn, USER_A, item_id, "k1", AT, choice, seen=seen
        )

    assert (error.value.left, error.value.currency) == (400, "PEN")
    assert (state(conn, item_id), types(conn, item_id)) == ("open", ["principal", "repayment"])


def test_an_entry_reversed_since_is_a_change_though_the_amount_is_the_same(conn):
    item_id = money(conn)
    seen = revision(conn, item_id)
    entry = ledger.record(conn, USER_A, item_id, AT, "repayment", 100, "tg:part")
    ledger.reverse(conn, USER_A, entry.entry_id, AT, "tg:back")

    with pytest.raises(BalanceChanged):
        ledger.done(conn, USER_A, item_id, "k1", AT, rest="paid", seen=seen)


def test_the_revision_shown_is_accepted_and_a_retry_is_still_the_same_request(conn):
    item_id = money(conn)
    seen = revision(conn, item_id)

    first = ledger.done(conn, USER_A, item_id, "k1", AT, rest="paid", seen=seen)
    second = ledger.done(conn, USER_A, item_id, "k1", AT, rest="paid", seen=seen)

    assert (first.new, second.new, second.completion_id) == (True, False, first.completion_id)


def test_nothing_left_since_the_question_is_not_a_change(conn):
    item_id = held(conn)
    seen = revision(conn, item_id)
    ledger.record(conn, USER_A, item_id, AT, "repayment", 500, "tg:all")

    with pytest.raises(ValueError) as error:
        ledger.done(conn, USER_A, item_id, "k1", AT, rest="paid", seen=seen)

    assert not isinstance(error.value, HasBalance)
