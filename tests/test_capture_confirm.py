import threading
import uuid
from collections.abc import Callable
from datetime import date
from decimal import Decimal

import psycopg
import pytest
from psycopg import Connection

from brain import callbacks, capture, capture_store, follow_up, items, ledger, lists, parse, replies, views
from brain.db.session import as_user
from brain.errors import AboveBalance, BalanceChanged, NotFound, SeveralPeople
from brain.parse import Part
from conftest import USER_A, USER_B, connect
from test_capture_create import AT, app, send  # noqa: F401  `app` is a fixture
from test_messages import Queue


def part_of(result: capture.Captured | capture.Proposed, kind: str) -> uuid.UUID:
    [part] = [p for p in result.parts if p.kind == kind]
    return part.id


def sent_message(database: str, conn: Connection, *item_ids: uuid.UUID) -> Callable[[], set[uuid.UUID]]:
    """Send one message with the items. Calling the result gives those whose message is marked for editing."""
    admin = psycopg.connect(database, autocommit=True)
    queue = Queue(admin, conn, USER_A)
    queue.send(*[queue.row(item_id) for item_id in item_ids])
    admin.execute("UPDATE outbox SET stale_at = NULL")

    def marked() -> set[uuid.UUID]:
        query = "SELECT item_id FROM outbox WHERE stale_at IS NOT NULL"
        return {item_id for (item_id,) in admin.execute(query)}

    return marked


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


def test_removing_money_while_confirming_leaves_no_entry_without_a_record(app: Connection, fresh_database: str) -> None:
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


def unmatched(app: Connection, message: str = "le pagué 200 a Ana") -> tuple[capture.Captured, uuid.UUID]:
    result = send(app, message)
    return result, part_of(result, "payment_new")


def counterparties(conn: Connection, item_id: uuid.UUID) -> list[str]:
    query = (
        "SELECT p.name FROM item_person AS i JOIN person AS p ON p.user_id = i.user_id AND p.id = i.person_id"
        " WHERE i.item_id = %s AND i.role = 'counterparty'"
    )
    with as_user(conn, USER_A):
        return [name for (name,) in conn.execute(query, [item_id])]


def state(conn: Connection, item_id: uuid.UUID) -> str:
    with as_user(conn, USER_A):
        return conn.execute("SELECT state FROM item WHERE id = %s", [item_id]).fetchone()[0]


@pytest.mark.parametrize(
    ("message", "name", "currency"),
    [
        ("le pagué 200 a Ana", "Ana", "PEN"),
        ("le pagué 200 dólares a Carla", "Carla", "USD"),
        ("me pagó 200 Rosa", "Rosa", "PEN"),
    ],
    ids=["known", "new", "owed"],
)
def test_a_payment_of_no_debt_records_the_debt_and_closes_it(
    app: Connection, message: str, name: str, currency: str
) -> None:
    result, part_id = unmatched(app, message)

    assert confirm(app, part_id) == "confirmed"
    assert confirm(app, part_id) == "confirmed"

    assert entries(app) == [
        (result.item_id, "principal", Decimal("200"), currency),
        (result.item_id, "repayment", Decimal("200"), currency),
    ]
    assert counterparties(app, result.item_id) == [name]
    assert state(app, result.item_id) == "done"
    assert len(lists.match(app, USER_A, "person", name)) == 1
    with as_user(app, USER_A):
        parts = capture_store.parts_in(app, USER_A, "telegram:1:0")
    assert {part.status for part in parts if part.kind in ("new_person", "person")} <= {"confirmed", "applied"}


def test_two_people_of_the_name_are_asked_before_a_payment_is_recorded(app: Connection) -> None:
    result, part_id = unmatched(app, "le pagué 200 a Carla")
    lists.add(app, USER_A, "person", "Carla Ruiz", ["Carla"])
    soto = lists.add(app, USER_A, "person", "Carla Soto", ["Carla"])

    with pytest.raises(SeveralPeople):
        confirm(app, part_id)
    assert entries(app) == []

    assert confirm(app, part_id, soto) == "confirmed"
    assert counterparties(app, result.item_id) == ["Carla Soto"]


def given_money(conn: Connection, item_id: uuid.UUID) -> None:
    ledger.set_money(conn, USER_A, item_id, AT, "owed", "USD")


def made_repeating(conn: Connection, item_id: uuid.UUID) -> None:
    day = items.Day(date(2026, 12, 31), date(2026, 12, 31))
    items.set_date(conn, USER_A, item_id, AT, "due", day)
    follow_up.set_repeat(conn, USER_A, item_id, AT, 1, "month")


def dropped(conn: Connection, item_id: uuid.UUID) -> None:
    ledger.drop(conn, USER_A, item_id, "k1", AT)


@pytest.mark.parametrize("change", [given_money, made_repeating, dropped])
def test_a_changed_item_refuses_the_payment_and_adds_nothing(app: Connection, change: Callable) -> None:
    result, part_id = unmatched(app, "le pagué 200 a Carla")
    change(app, result.item_id)

    with pytest.raises(ValueError):
        confirm(app, part_id)

    assert entries(app) == []
    assert lists.match(app, USER_A, "person", "Carla") == []
    assert confirm_status(app, part_id) == "offered"


def test_a_removed_payment_offer_records_nothing(app: Connection) -> None:
    result, part_id = unmatched(app)

    assert capture.remove_part(app, USER_A, part_id, AT).status == "removed"
    assert confirm(app, part_id) == "removed"
    assert entries(app) == []


def test_a_time_swap_marks_the_message_and_says_which_time(app: Connection, fresh_database: str) -> None:
    result = send(app, "llamar a Ana a las 8")
    part_id = part_of(result, "date")
    marked = sent_message(fresh_database, app, result.item_id)

    with pytest.raises(ValueError, match="which of the two"):
        confirm_alone(app, part_id, None)
    with pytest.raises(ValueError, match="not one of the two"):
        confirm(app, part_id, "0930")
    assert marked() == set()

    confirm_alone(app, part_id, "2000")  # the time it already has
    assert marked() == set()

    confirm_alone(app, part_id, "0800")

    assert marked() == {result.item_id}


def confirm_alone(conn: Connection, part_id: uuid.UUID, choice: str | None) -> None:
    """A confirm that does not toggle."""
    with as_user(conn, USER_A):
        capture.confirm_part_in(conn, USER_A, part_id, AT, choice, toggles=False)


def test_an_added_person_marks_the_message(app: Connection, fresh_database: str) -> None:
    result = send(app, "almorzar con Carla")
    marked = sent_message(fresh_database, app, result.item_id)

    confirm(app, part_of(result, "new_person"))

    assert marked() == {result.item_id}


def test_a_payment_marks_the_message_of_the_item_chosen(app: Connection, fresh_database: str) -> None:
    item_id = debt(app)
    marked = sent_message(fresh_database, app, item_id)

    confirm(app, payment(app, "100", item_id), item_id)

    assert marked() == {item_id}


BATHROOM = "Remodelación del baño"
EXTENSION = "Ampliación del baño"
MADE_LINE = f"📁 {BATHROOM}"
ADD_BUTTON = "Crear proyecto «Remodelación del ba…»"


def proposed_project(conn: Connection, message_id: int = 1) -> tuple[uuid.UUID, uuid.UUID, str]:
    """An item that offers to create the project: the item, the part and the message's key."""
    result = send(conn, "comprar pintura", message_id)
    key = items.source_key("telegram", message_id, 0)
    part = (Part("new_project", {"name": BATHROOM}), "offered")
    with as_user(conn, USER_A):
        first = len(capture_store.parts_in(conn, USER_A, key))
        [added] = capture_store.add_in(conn, USER_A, AT, key, result.item_id, [part], first)
    return result.item_id, added.id, key


def reply_of(conn: Connection, key: str) -> tuple[str, list[str]]:
    with as_user(conn, USER_A):
        text, keyboard = replies.of_source(conn, USER_A, key)
    return text, [button["text"] for row in keyboard for button in row]


def projects(conn: Connection) -> list[tuple]:
    with as_user(conn, USER_A):
        query = "SELECT id, archived_at IS NULL FROM project WHERE lower(name) = lower(%s)"
        return conn.execute(query, [BATHROOM]).fetchall()


def project_of(conn: Connection, item_id: uuid.UUID) -> uuid.UUID | None:
    with as_user(conn, USER_A):
        return views.get_in(conn, USER_A, item_id).item.project_id


def test_a_new_project_is_offered_and_not_made(app: Connection) -> None:
    item_id, _, key = proposed_project(app)

    text, buttons = reply_of(app, key)

    assert f"{MADE_LINE} (sin crear)" in text.split("\n")
    assert ADD_BUTTON in buttons
    assert (projects(app), project_of(app, item_id)) == ([], None)


def test_the_tap_makes_one_project_and_links_it(app: Connection) -> None:
    item_id, part_id, key = proposed_project(app)

    assert [confirm(app, part_id), confirm(app, part_id)] == ["confirmed", "confirmed"]

    [(project_id, _)] = projects(app)
    assert project_of(app, item_id) == project_id
    text, buttons = reply_of(app, key)
    assert MADE_LINE in text.split("\n")
    assert ADD_BUTTON not in buttons


@pytest.mark.parametrize("archived", [False, True], ids=["made since", "archived"])
def test_a_project_of_that_name_is_linked_and_no_second_made(app: Connection, archived: bool) -> None:
    item_id, part_id, _ = proposed_project(app)
    project_id = lists.add(app, USER_A, "project", BATHROOM)
    if archived:
        lists.archive(app, USER_A, "project", project_id, AT)

    confirm(app, part_id)

    assert projects(app) == [(project_id, True)]
    assert project_of(app, item_id) == project_id


def test_an_item_given_a_project_first_is_left_as_it_was(app: Connection) -> None:
    item_id, part_id, _ = proposed_project(app)
    other = lists.add(app, USER_A, "project", "Otra obra")
    items.edit(app, USER_A, item_id, AT, project_id=other)

    tapped = replies.tap(app, USER_A, AT, *callbacks.unpack(callbacks.pack(callbacks.CHOOSE_PART, part_id, "")))

    assert tapped.toast == "Eso ya no aplica"
    assert (project_of(app, item_id), projects(app)) == (other, [])


def test_the_next_message_links_the_project_made(app: Connection) -> None:
    _, part_id, _ = proposed_project(app)
    confirm(app, part_id)

    result = send(app, f"comprar brochas para {BATHROOM}", 2)

    kinds = [part.kind for part in result.parts]
    assert "project" in kinds and "new_project" not in kinds
    assert project_of(app, result.item_id) == projects(app)[0][0]


def test_a_project_only_private_items_use_is_not_offered(app: Connection) -> None:
    project_id = lists.add(app, USER_A, "project", BATHROOM)
    items.create(app, USER_A, AT, "secreto", project_id=project_id, is_private=True)
    offer = Part("new_project", {"name": BATHROOM})
    reading = parse.Reading((offer,), "comprar pintura", "comprar pintura")

    with as_user(app, USER_A):
        assert capture._without_hidden_names(app, USER_A, reading).parts == ()


def test_a_key_without_private_items_is_not_offered_nor_given_their_project(app: Connection) -> None:
    result = capture.capture(app, USER_A, AT, f"pintar para la {EXTENSION}", "telegram", 1, see_private=False)
    [offer] = [part for part in result.parts if part.kind == "new_project"]
    project_id = lists.add(app, USER_A, "project", EXTENSION)
    items.create(app, USER_A, AT, "secreto", project_id=project_id, is_private=True)

    with pytest.raises(ValueError):
        capture.confirm_part(app, USER_A, offer.id, AT, see_private=False)
    again = capture.capture(app, USER_A, AT, f"pintar para la {EXTENSION}", "telegram", 2, see_private=False)

    assert project_of(app, result.item_id) is None
    assert "new_project" not in [part.kind for part in again.parts]
