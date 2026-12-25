import threading
import uuid
from collections.abc import Callable
from datetime import date
from decimal import Decimal

import pytest
from psycopg import Connection

from brain import capture, capture_store, follow_up, items, ledger, lists
from brain.db.session import as_user
from brain.errors import AboveBalance, BalanceChanged, NotFound
from brain.parse import Part
from conftest import USER_A, USER_B, connect
from test_capture_create import AT, app, send  # noqa: F401  `app` is a fixture


def part_of(result: capture.Captured | capture.Proposed, kind: str) -> uuid.UUID:
    [part] = [p for p in result.parts if p.kind == kind]
    return part.id


def confirm(conn: Connection, part_id: uuid.UUID, choice: str | uuid.UUID | None = None) -> str:
    return capture.confirm_part(conn, USER_A, part_id, AT, choice).status


def entries(conn: Connection) -> list[tuple]:
    with as_user(conn, USER_A):
        # Entries of one instant have no order of their own: by item, type and amount.
        query = "SELECT item_id, entry_type, amount, currency FROM ledger_entry ORDER BY item_id, entry_type, amount"
        return conn.execute(query).fetchall()


def debt(conn: Connection, amount: int = 500, currency: str = "PEN", title: str = "debo a Ana") -> uuid.UUID:
    [ana] = lists.match(conn, USER_A, "person", "Ana")
    item_id = items.create(conn, USER_A, AT, title, people=[(ana, "counterparty")]).item_id
    ledger.set_money(conn, USER_A, item_id, AT, "owe", currency)
    ledger.record(conn, USER_A, item_id, AT, "principal", amount, str(uuid.uuid4()))
    return item_id


def payment(
    conn: Connection, amount: str, *item_ids: uuid.UUID, currency: str = "PEN", direction: str = "owe"
) -> uuid.UUID:
    items_offered = [{"item_id": str(each), "currency": currency} for each in item_ids]
    value = {"amount": amount, "direction": direction, "items": items_offered}
    with as_user(conn, USER_A):
        [added] = capture_store.add_in(conn, USER_A, AT, "telegram:9:0", None, [(Part("payment", value), "offered")])
    return added.id


def confirm_status(conn: Connection, part_id: uuid.UUID) -> str:
    with as_user(conn, USER_A):
        return capture_store.part_in(conn, USER_A, part_id).status


def test_the_amount_is_recorded_once(app: Connection) -> None:
    result = send(app, "pagarle 900 dólares a Ana")

    assert confirm(app, part_of(result, "amount")) == "confirmed"
    assert confirm(app, part_of(result, "amount")) == "confirmed"

    assert entries(app) == [(result.item_id, "principal", Decimal("900"), "USD")]


def test_cents_are_recorded_exactly(app: Connection) -> None:
    result = send(app, "debo 50,50 soles a Ana")

    confirm(app, part_of(result, "amount"))

    assert [amount for _, _, amount, _ in entries(app)] == [Decimal("50.50")]


def test_a_changed_currency_is_set_first(app: Connection) -> None:
    result = send(app, "pagarle 900 dólares a Ana")

    confirm(app, part_of(result, "amount"), "PEN")

    assert entries(app) == [(result.item_id, "principal", Decimal("900"), "PEN")]


def test_the_direction_comes_before_the_amount(app: Connection) -> None:
    result = send(app, "80 soles de luz")

    with pytest.raises(ValueError):
        confirm(app, part_of(result, "amount"))
    with pytest.raises(ValueError):
        confirm(app, part_of(result, "direction"))
    assert confirm(app, part_of(result, "direction"), "owe") == "confirmed"
    assert confirm(app, part_of(result, "amount")) == "confirmed"

    assert entries(app) == [(result.item_id, "principal", Decimal("80"), "PEN")]


def test_a_deposit_is_added_to_the_held_item(app: Connection) -> None:
    first = send(app, "guardé 500 soles de mamá")
    confirm(app, part_of(first, "amount"))
    second = send(app, "guardé 200 soles de mamá", 2)

    assert confirm(app, part_of(second, "deposit")) == "confirmed"

    assert [(item, amount) for item, _, amount, _ in entries(app)] == [(first.item_id, 200), (first.item_id, 500)]


def test_a_payment_of_one_item_needs_no_choice(app: Connection) -> None:
    owed = debt(app)

    assert confirm(app, payment(app, "200", owed)) == "confirmed"

    assert (owed, "repayment", Decimal("200"), "PEN") in entries(app)


def test_a_payment_of_two_items_takes_the_one_picked(app: Connection) -> None:
    first, second = debt(app), debt(app, title="debo otra vez")
    part_id = payment(app, "200", first, second)

    with pytest.raises(ValueError):
        confirm(app, part_id)
    with pytest.raises(ValueError):
        confirm(app, part_id, uuid.uuid4())
    confirm(app, part_id, second)

    assert [entry[0] for entry in entries(app) if entry[1] == "repayment"] == [second]


def test_a_repeating_item_records_an_occurrence_payment(app: Connection) -> None:
    day = items.Day(date(2026, 12, 31), date(2026, 12, 31))
    bill = items.create(app, USER_A, AT, "internet", dates={"due": day}).item_id
    follow_up.set_repeat(app, USER_A, bill, AT, 1, "month")
    ledger.set_money(app, USER_A, bill, AT, "owe", "PEN")

    confirm(app, payment(app, "120", bill))

    assert entries(app) == [(bill, "occurrence_payment", Decimal("120"), "PEN")]


def test_an_amount_above_the_balance_stays_offered(app: Connection) -> None:
    part_id = payment(app, "600", debt(app))

    with pytest.raises(AboveBalance):
        confirm(app, part_id)

    assert len(entries(app)) == 1
    assert confirm_status(app, part_id) == "offered"


def above(conn: Connection, part_id: uuid.UUID, choice: str, item_id: uuid.UUID, seen: int = 1) -> str:
    return capture.confirm_part(conn, USER_A, part_id, AT, item_id, above=choice, seen=seen).status


@pytest.mark.parametrize(
    "choice, written",
    [("rest", [("repayment", 500)]), ("raise", [("adjustment_up", 100), ("repayment", 600)])],
)
def test_a_choice_above_the_balance_confirms_the_part(app: Connection, choice: str, written: list) -> None:
    item_id = debt(app)
    part_id = payment(app, "600", item_id)

    assert above(app, part_id, choice, item_id) == "confirmed"
    assert confirm(app, part_id, item_id) == "confirmed"

    assert [(kind, amount) for _, kind, amount, _ in entries(app) if kind != "principal"] == written


def test_a_choice_of_another_revision_is_refused(app: Connection) -> None:
    item_id = debt(app)
    part_id = payment(app, "600", item_id)

    with pytest.raises(BalanceChanged):
        above(app, part_id, "raise", item_id, seen=0)

    assert (len(entries(app)), confirm_status(app, part_id)) == (1, "offered")


def test_a_record_in_another_currency_refuses_the_tap(app: Connection) -> None:
    part_id = payment(app, "200", debt(app, currency="USD"))

    with pytest.raises(ValueError):
        confirm(app, part_id)

    assert confirm_status(app, part_id) == "offered"


@pytest.mark.parametrize(
    ("message", "kind", "choice"),
    [("pagarle 900 dólares a Ana", "amount", None), ("80 soles de luz", "direction", "owe")],
)
def test_a_dropped_item_refuses(app: Connection, message: str, kind: str, choice: str | None) -> None:
    result = send(app, message)
    ledger.drop(app, USER_A, result.item_id, "k1", AT)

    with pytest.raises(ValueError):
        confirm(app, part_of(result, kind), choice)

    assert confirm_status(app, part_of(result, kind)) == "offered"


def at_once(app: Connection, dsn: str, first: Callable, second: Callable) -> list:
    """Run `second` on another connection while `first` still holds its locks. Return what `second` did."""
    outcome = []

    def run(conn: Connection) -> None:
        try:
            outcome.append(second(conn))
        except Exception as error:  # Kept for the test to look at.
            outcome.append(error)

    with connect(dsn, "app") as other:
        with as_user(app, USER_A):
            first(app)
            thread = threading.Thread(target=run, args=[other])
            thread.start()
            thread.join(0.5)
            assert thread.is_alive()
        thread.join(10)
    return outcome


def test_two_connections_write_one_payment(app: Connection, fresh_database: str) -> None:
    first, second = debt(app), debt(app, title="debo otra vez")
    part_id = payment(app, "200", first, second)

    [outcome] = at_once(
        app,
        fresh_database,
        lambda c: capture.confirm_part_in(c, USER_A, part_id, AT, first),
        lambda c: capture.confirm_part(c, USER_A, part_id, AT, second),
    )

    assert outcome.status == "confirmed"
    assert [entry[0] for entry in entries(app) if entry[1] == "repayment"] == [first]


def test_removing_money_while_confirming_leaves_no_entry_without_a_record(
    app: Connection, fresh_database: str
) -> None:
    result = send(app, "pagarle 900 dólares a Ana")

    [outcome] = at_once(
        app,
        fresh_database,
        lambda c: capture.remove_part_in(c, USER_A, part_of(result, "money"), AT),
        lambda c: capture.confirm_part(c, USER_A, part_of(result, "amount"), AT),
    )

    assert outcome.status == "removed"
    assert entries(app) == []


def test_another_users_part_is_not_found(app: Connection) -> None:
    result = send(app, "pagarle 900 dólares a Ana")

    with pytest.raises(NotFound):
        capture.confirm_part(app, USER_B, part_of(result, "amount"), AT)
