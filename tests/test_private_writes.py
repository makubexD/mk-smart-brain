"""Writes by a key that may not see private items: their ids are not found and no answer carries one."""

import threading
import uuid
from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal

import psycopg
import pytest
from psycopg import Connection

from brain import actions, capture, capture_store, follow_up, items, ledger, lists, money_actions, states
from brain.db.session import as_user
from brain.errors import HeldOpen, NotFound, PrivateRefused, Stale
from conftest import USER_A, connect
from seed import SEEDS
from test_capture_money import AT, pay_item, rows, title


@pytest.fixture
def app(fresh_database: str) -> Iterator[Connection]:
    with psycopg.connect(fresh_database) as conn:
        SEEDS["app_user"](conn, USER_A)
    with connect(fresh_database, "app") as conn:
        yield conn


def add(conn: Connection, title: str = "Cuenta", **fields: object) -> uuid.UUID:
    return items.create(conn, USER_A, AT, title, **fields).item_id


def lock(conn: Connection, item_id: uuid.UUID, **options: object) -> None:
    with as_user(conn, USER_A):
        actions.lock_for_change(conn, USER_A, item_id, see_private=False, **options)


def test_a_private_item_is_not_found_to_change(app: Connection) -> None:
    hidden, shown = add(app, is_private=True), add(app)

    for item_id, other_id in ((hidden, None), (hidden, shown), (shown, hidden)):
        with pytest.raises(NotFound):
            lock(app, item_id, other_id=other_id)
    lock(app, shown)


def test_an_old_version_of_a_private_item_is_not_found(app: Connection) -> None:
    hidden, shown = add(app, is_private=True), add(app)
    old = AT - timedelta(days=1)

    with pytest.raises(NotFound):
        lock(app, hidden, version=old)
    with pytest.raises(Stale):
        lock(app, shown, version=old)


def test_a_private_pay_item_is_not_waited_for(app: Connection) -> None:
    awaited, shown = pay_item(app), add(app)
    items.edit(app, USER_A, awaited, AT, is_private=True)

    with (
        as_user(app, USER_A),
        pytest.raises(NotFound),
        actions.changing_item(app, USER_A, AT, shown, other_id=awaited, waits=True, see_private=False),
    ):
        follow_up.set_wait_in(app, USER_A, shown, AT, awaited)

    assert follow_up.rhythm(app, USER_A, shown).awaited_id is None


@pytest.mark.parametrize("read", [follow_up.next_reminder, follow_up.rhythm, follow_up.owed])
def test_what_a_private_item_comes_back_with_is_not_found(app: Connection, read) -> None:
    item_id = pay_item(app)
    ledger.set_money(app, USER_A, item_id, AT, "owe", "PEN")
    when = (AT,) if read is follow_up.owed else ()
    expected = read(app, USER_A, item_id, *when, see_private=False)
    items.edit(app, USER_A, item_id, AT, is_private=True)

    assert read(app, USER_A, item_id, *when) == expected
    with pytest.raises(NotFound):
        read(app, USER_A, item_id, *when, see_private=False)


def test_the_entry_of_a_private_item_is_not_found(app: Connection) -> None:
    item_id = add(app, is_private=True)
    ledger.set_money(app, USER_A, item_id, AT, "owe", "PEN")
    entry_id = ledger.record(app, USER_A, item_id, AT, "principal", Decimal(10), "k1").entry_id

    with as_user(app, USER_A), pytest.raises(NotFound):
        money_actions.reverse_shown_in(app, USER_A, item_id, entry_id, AT, "k2", see_private=False)

    assert len(ledger.history(app, USER_A, item_id)) == 1


def held(conn: Connection, person_id: uuid.UUID, **fields: object) -> uuid.UUID:
    item_id = add(conn, people=[(person_id, "counterparty")], **fields)
    ledger.set_money(conn, USER_A, item_id, AT, "held", "PEN")
    return item_id


@pytest.mark.parametrize("see_private", [True, False])
def test_a_private_holder_is_not_named_on_undo_drop(app: Connection, see_private: bool) -> None:
    ana = lists.add(app, USER_A, "person", "Ana")
    dropped = held(app, ana)
    ledger.drop(app, USER_A, dropped, "k1", AT)
    holder = held(app, ana, is_private=True)

    with (
        as_user(app, USER_A),
        pytest.raises(HeldOpen) as refused,
        actions.changing_item(app, USER_A, AT, dropped, see_private=see_private),
    ):
        ledger.undo_drop_in(app, USER_A, dropped, AT)

    assert refused.value.item_id == (holder if see_private else None)


def keep(conn: Connection, person_id: uuid.UUID, key: str, **options: object) -> uuid.UUID | None:
    with as_user(conn, USER_A):
        return money_actions.held_item_in(conn, USER_A, AT, person_id, key, "Dinero de Ana", **options)


def test_a_private_holder_is_not_returned(app: Connection) -> None:
    ana = person(app, "Ana")
    holder = held(app, ana, is_private=True)

    with pytest.raises(HeldOpen) as refused:
        keep(app, ana, "k1", see_private=False)

    assert refused.value.item_id is None
    assert keep(app, ana, "k1") == holder
    assert len(rows(app, "SELECT 1 FROM item")) == 2  # the holder and the public one that shows her


def test_a_repeated_key_of_an_item_made_private_is_not_found(app: Connection) -> None:
    ana = lists.add(app, USER_A, "person", "Ana")
    item_id = keep(app, ana, "k1", see_private=False)
    assert keep(app, ana, "k1", see_private=False) == item_id
    items.edit(app, USER_A, item_id, AT, is_private=True)

    with pytest.raises(NotFound):
        keep(app, ana, "k1", see_private=False)
    assert keep(app, ana, "k1") == item_id


@pytest.mark.parametrize("drop", ["states", "ledger"])
@pytest.mark.parametrize("see_private", [True, False])
def test_a_private_waiter_is_released_and_not_named(app: Connection, drop: str, see_private: bool) -> None:
    awaited, shown, hidden = add(app), add(app), add(app, is_private=True)
    for waiter in (shown, hidden):
        follow_up.set_wait(app, USER_A, waiter, AT, awaited)
    later = AT + timedelta(hours=1)

    if drop == "states":
        dropped = states.drop(app, USER_A, awaited, later, see_private=see_private)
    else:
        dropped = ledger.drop(app, USER_A, awaited, "k1", later, see_private=see_private)

    assert set(dropped.released) == ({shown, hidden} if see_private else {shown})
    assert follow_up.rhythm(app, USER_A, hidden).awaited_id is None
    assert rows(app, "SELECT updated_at FROM item WHERE id = %s", hidden) == [(later,)]


def send(conn: Connection, message: str, message_id: int = 1, *, see_private: bool = False):
    return capture.capture(conn, USER_A, AT, message, "telegram", message_id, see_private=see_private)


def part_of(result, kind: str):
    [part] = [each for each in result.parts if each.kind == kind]
    return part


def confirm(conn: Connection, part, choice: object = None, **options: object):
    return capture.confirm_part(conn, USER_A, part.id, AT, choice, see_private=False, **options)


def remove(conn: Connection, part):
    return capture.remove_part(conn, USER_A, part.id, AT, see_private=False)


def status(conn: Connection, part) -> str:
    return rows(conn, "SELECT status FROM capture_part WHERE id = %s", part.id)[0][0]


def make_private(conn: Connection, item_id: uuid.UUID) -> None:
    items.edit(conn, USER_A, item_id, AT, is_private=True)


def person(conn: Connection, name: str, words: list[str] | None = None) -> uuid.UUID:
    """A person a public item uses."""
    person_id = lists.add(conn, USER_A, "person", name, words or [])
    add(conn, "Saludar", people=[(person_id, "with")])
    return person_id


def hidden_person(conn: Connection, name: str) -> uuid.UUID:
    person_id = lists.add(conn, USER_A, "person", name)
    add(conn, "Secreto", people=[(person_id, "with")], is_private=True)
    return person_id


def debt(conn: Connection, person_id: uuid.UUID, amount: str = "80") -> uuid.UUID:
    item_id = add(conn, people=[(person_id, "counterparty")])
    ledger.set_money(conn, USER_A, item_id, AT, "owed", "PEN")
    ledger.record(conn, USER_A, item_id, AT, "principal", Decimal(amount), f"test:{item_id}")
    return item_id


def entries(conn: Connection, item_id: uuid.UUID) -> int:
    return len(ledger.history(conn, USER_A, item_id))


@pytest.mark.parametrize("above", [None, capture.ABOVE_REST, capture.ABOVE_RAISE])
def test_a_payment_is_not_recorded_on_a_private_item(app: Connection, above: str | None) -> None:
    item_id = debt(app, person(app, "Ana"))
    part = part_of(send(app, "Ana me pagó 100" if above else "Ana me pagó 50"), "payment")
    make_private(app, item_id)

    with pytest.raises(NotFound):
        confirm(app, part, item_id, above=above, seen=1)
    with pytest.raises(NotFound):
        confirm(app, part)

    assert entries(app, item_id) == 1
    assert status(app, part) == "offered"


def test_a_payment_offered_on_two_items_shows_the_visible_one(app: Connection) -> None:
    ana = person(app, "Ana")
    shown, hidden = debt(app, ana), debt(app, ana)
    part = part_of(send(app, "Ana me pagó 50"), "payment")
    assert len(part.value["items"]) == 2
    make_private(app, hidden)

    repeated = part_of(send(app, "Ana me pagó 50"), "payment")
    with pytest.raises(NotFound):
        confirm(app, part, hidden)
    confirmed = confirm(app, part)

    for each in (repeated, confirmed):
        assert [offered["item_id"] for offered in each.value["items"]] == [str(shown)]
    assert (entries(app, shown), entries(app, hidden)) == (2, 1)
    assert confirm(app, part).value == confirmed.value


@pytest.mark.parametrize("message", ["Ana me pagó 50", "80 soles de luz"], ids=["payment", "item"])
def test_a_repeated_message_of_a_private_item_is_not_found(app: Connection, message: str) -> None:
    debt_id = debt(app, person(app, "Ana"))
    first = send(app, message)
    make_private(app, getattr(first, "item_id", debt_id))

    with pytest.raises(NotFound):
        send(app, message)

    assert send(app, message, see_private=True).parts


def test_a_private_item_of_a_message_takes_no_tap(app: Connection) -> None:
    result = send(app, "80 soles de luz")
    part = part_of(result, "direction")
    make_private(app, result.item_id)

    with pytest.raises(NotFound):
        confirm(app, part, "owe")
    with pytest.raises(NotFound):
        remove(app, part)

    assert status(app, part) == "offered"
    assert rows(app, "SELECT 1 FROM money") == []


def test_removing_a_lock_needs_to_see_private_items(app: Connection) -> None:
    result = send(app, "🔒 cita médica", see_private=True)
    part = part_of(result, "lock")

    with pytest.raises(NotFound):
        remove(app, part)
    items.edit(app, USER_A, result.item_id, AT, is_private=False)
    with pytest.raises(PrivateRefused):
        remove(app, part)

    assert status(app, part) == "applied"


@pytest.mark.parametrize("message", ["Ana me pagó 50", "quedé con Beto"], ids=["payment_new", "new_person"])
def test_a_hidden_name_is_not_taken(app: Connection, message: str) -> None:
    person(app, "Ana")
    result = send(app, message)
    [part] = [each for each in result.parts if each.kind in ("payment_new", "new_person")]
    name = part.value["name"]
    # The name is taken after the offer, by someone only a private item uses.
    if name == "Ana":
        lists.rename(app, USER_A, "person", lists.match(app, USER_A, "person", "Ana")[0], "Otra")
    hidden_person(app, name)

    with pytest.raises(ValueError, match="already a person"):
        confirm(app, part)

    assert status(app, part) == "offered"
    assert rows(app, "SELECT 1 FROM money") == []


def test_a_hidden_person_is_not_chosen(app: Connection) -> None:
    shown, hidden = person(app, "Ana Ruiz", ["Ana"]), person(app, "Ana Soto", ["Ana"])
    result = send(app, "almorzar con Ana")
    part = part_of(result, "person")
    assert len(part.value["people"]) == 2
    for item_id, *_ in rows(app, "SELECT item_id FROM item_person WHERE person_id = %s", hidden):
        make_private(app, item_id)

    with pytest.raises(NotFound):
        confirm(app, part, hidden)
    assert part_of(send(app, "almorzar con Ana"), "person").value["people"] == [str(shown)]
    assert confirm(app, part, shown).value["people"] == [str(shown)]


@pytest.mark.parametrize("see_private", [True, False])
def test_a_hidden_person_is_not_given(app: Connection, see_private: bool) -> None:
    hidden, item_id = hidden_person(app, "Rosa"), add(app)

    with as_user(app, USER_A):
        if not see_private:
            with pytest.raises(NotFound):
                actions.give_in(app, USER_A, item_id, AT, "person_with", hidden, see_private=False)
        else:
            actions.give_in(app, USER_A, item_id, AT, "person_with", hidden)

    assert len(rows(app, "SELECT 1 FROM item_person WHERE item_id = %s", item_id)) == int(see_private)


def test_a_wait_and_a_deposit_on_items_made_private_are_left_out(app: Connection) -> None:
    awaited = pay_item(app)
    holder = held(app, person(app, "mamá"))
    waiting = send(app, "cuando me paguen comprar zapatos")
    keeping = send(app, "guardé 200 soles de mamá", 2)
    wait, deposit = part_of(waiting, "wait"), part_of(keeping, "deposit")
    make_private(app, awaited)
    make_private(app, holder)

    again = send(app, "cuando me paguen comprar zapatos")
    assert [part for part in again.parts if part.kind == "wait"] == []
    assert again.item_id == waiting.item_id
    with pytest.raises(NotFound):
        send(app, "guardé 200 soles de mamá", 2)  # nothing is left of it
    with pytest.raises(NotFound):
        remove(app, wait)
    with pytest.raises(NotFound):
        confirm(app, deposit)

    assert follow_up.rhythm(app, USER_A, waiting.item_id).awaited_id == awaited
    assert entries(app, holder) == 0


def test_a_private_pay_item_is_not_picked(app: Connection) -> None:
    result = send(app, "cuando me paguen comprar zapatos")
    part = part_of(result, "pay_item")
    hidden = pay_item(app)
    make_private(app, hidden)

    with pytest.raises(NotFound):
        confirm(app, part, hidden)
    confirm(app, part, 15)

    awaited = follow_up.rhythm(app, USER_A, result.item_id).awaited_id
    assert awaited not in (None, hidden)


def test_a_confirmed_direction_does_not_name_a_private_holder(app: Connection) -> None:
    ana = person(app, "Ana")
    held(app, ana, is_private=True)
    result = send(app, "80 soles de Ana")
    part = part_of(result, "direction")

    with pytest.raises(HeldOpen) as refused:
        confirm(app, part, "held")

    assert refused.value.item_id is None
    assert status(app, part) == "offered"
    assert title(app, result.item_id)


@pytest.mark.parametrize("drop", ["states", "ledger"])
def test_a_private_item_is_not_dropped(app: Connection, drop: str) -> None:
    item_id = debt(app, person(app, "Ana"))
    make_private(app, item_id)

    with pytest.raises(NotFound):
        if drop == "states":
            states.drop(app, USER_A, item_id, AT, see_private=False)
        else:
            ledger.drop(app, USER_A, item_id, "k1", AT, see_private=False)
    with pytest.raises(NotFound):
        ledger.drop(app, USER_A, item_id, "k2", AT, "keep", see_private=False)

    assert rows(app, "SELECT state FROM item WHERE id = %s", item_id) == [("open",)]


def test_a_hidden_person_gets_no_held_item(app: Connection) -> None:
    rosa = hidden_person(app, "Rosa")

    with pytest.raises(NotFound):
        keep(app, rosa, "k1", see_private=False)

    assert len(rows(app, "SELECT 1 FROM item")) == 1


def test_a_reversal_asks_after_the_item_lock(app: Connection, fresh_database: str) -> None:
    item_id = debt(app, person(app, "Ana"))
    [entry] = ledger.history(app, USER_A, item_id)
    raised: list[Exception] = []

    def reverse() -> None:
        try:
            with as_user(app, USER_A):
                money_actions.reverse_shown_in(app, USER_A, item_id, entry.id, AT, "k2", see_private=False)
        except NotFound as error:
            raised.append(error)

    with connect(fresh_database, "app") as other:
        with as_user(other, USER_A):
            other.execute("UPDATE item SET is_private = true WHERE id = %s", [item_id])
            thread = threading.Thread(target=reverse)
            thread.start()
            thread.join(0.5)
            assert thread.is_alive()  # it waits for the item
        thread.join(10)

    assert len(raised) == 1
    assert entries(app, item_id) == 1


def test_capture_does_not_wait_for_an_item_made_private_meanwhile(app: Connection, monkeypatch) -> None:
    hidden = pay_item(app)
    make_private(app, hidden)
    # As read just before the item was made private.
    monkeypatch.setattr(capture_store, "_pay_items", lambda *args: [hidden])

    made = send(app, "cuando me paguen comprar zapatos")

    assert [part for part in made.parts if part.kind == "wait"] == []
    assert follow_up.rhythm(app, USER_A, made.item_id).awaited_id is None
    assert title(app, made.item_id) == "cuando me paguen comprar zapatos"


@pytest.mark.parametrize(
    ("kind", "name", "words", "message"),
    [
        ("project", "azotea", [], "limpiar la azotea"),
        ("category", "Cuidado", ["ortodoncista"], "llamar al ortodoncista"),
    ],
    ids=["project", "category"],
)
def test_an_entry_only_private_items_use_now_leaves_the_parts(
    app: Connection, kind: str, name: str, words: list[str], message: str
) -> None:
    entry_id = lists.add(app, USER_A, kind, name, words)
    made = send(app, message)
    part = part_of(made, kind)
    items.edit(app, USER_A, made.item_id, AT, **{f"{kind}_id": None})
    add(app, "Secreto", is_private=True, **{f"{kind}_id": entry_id})

    assert kind not in {each.kind for each in send(app, message).parts}
    with pytest.raises(NotFound):
        remove(app, part)
    assert kind in {each.kind for each in send(app, message, see_private=True).parts}


@pytest.mark.parametrize(
    ("kind", "name", "words", "message"),
    [
        ("project", "azotea", [], "limpiar la azotea"),
        ("category", "Cuidado", ["ortodoncista"], "llamar al ortodoncista"),
        ("person", "Rosa", [], "almorzar con Rosa"),
    ],
    ids=["project", "category", "person"],
)
def test_removing_the_last_public_use_of_an_entry_works(
    app: Connection, kind: str, name: str, words: list[str], message: str
) -> None:
    entry_id = lists.add(app, USER_A, kind, name, words)
    shared = {"people": [(entry_id, "with")]} if kind == "person" else {f"{kind}_id": entry_id}
    add(app, "Secreto", is_private=True, **shared)
    add(app, "Publico", **shared)
    made = send(app, message)
    part = part_of(made, kind)
    for (other,) in rows(app, "SELECT id FROM item WHERE title = 'Publico'"):
        make_private(app, other)  # the message's item is now the last public use

    assert remove(app, part).status == "removed"
    assert status(app, part) == "removed"
