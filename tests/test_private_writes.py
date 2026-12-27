"""Writes by a key that may not see private items: their ids are not found and no answer carries one."""

import uuid
from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal

import psycopg
import pytest
from psycopg import Connection

from brain import actions, follow_up, items, ledger, lists, money_actions, states
from brain.db.session import as_user
from brain.errors import HeldOpen, NotFound, Stale
from conftest import USER_A, connect
from seed import SEEDS
from test_capture_money import AT, pay_item, rows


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
    ana = lists.add(app, USER_A, "person", "Ana")
    holder = held(app, ana, is_private=True)

    with pytest.raises(HeldOpen) as refused:
        keep(app, ana, "k1", see_private=False)

    assert refused.value.item_id is None
    assert keep(app, ana, "k1") == holder
    assert len(rows(app, "SELECT 1 FROM item")) == 1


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
