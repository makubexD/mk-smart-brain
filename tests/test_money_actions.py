"""The rules of an item's money (spec-money.md sections 4 and 5)."""

from decimal import Decimal

import pytest

from brain import ledger, lists, money_actions
from brain.db.session import as_user
from test_messages import (  # noqa: F401  `admin` and the like are fixtures
    NOW,
    admin,
    conn,
    create,
    user,
)  # fmt: skip


def money(conn, user, direction="owe", **fields):
    item_id = create(conn, user)
    ledger.set_money(conn, user, item_id, NOW, direction, "PEN", **fields)
    return item_id


def balance(conn, user, item_id):
    with as_user(conn, user):
        return ledger.balance_in(conn, user, item_id)


def version(admin, item_id):
    return admin.execute("SELECT updated_at FROM item WHERE id = %s", [item_id]).fetchone()[0]


def test_an_advances_total_survives_a_change_of_currency(conn, user):
    item_id = money(conn, user, "advance", agreed_total=Decimal(500))

    with as_user(conn, user):
        money_actions.change_currency_in(conn, user, item_id, NOW, "USD")

    record = balance(conn, user, item_id)
    assert (record.currency, record.agreed_total) == ("USD", Decimal(500))


def test_the_same_direction_writes_nothing(conn, user):
    item_id = money(conn, user, "advance", agreed_total=Decimal(500))

    with as_user(conn, user):
        money_actions.change_direction_in(conn, user, item_id, NOW, "advance")

    assert balance(conn, user, item_id).agreed_total == Decimal(500)


def test_an_amount_in_another_currency_is_refused(conn, user):
    item_id = money(conn, user, "advance")

    with as_user(conn, user), pytest.raises(ValueError, match="another currency"):
        money_actions.set_field_in(conn, user, item_id, NOW, "agreed_total", Decimal(5), "USD")

    assert balance(conn, user, item_id).agreed_total is None


def held(conn, user, person_id, key):
    with as_user(conn, user):
        return money_actions.held_item_in(conn, user, NOW, person_id, key, "Dinero de Ana")


def test_held_money_goes_to_the_open_item_or_a_new_one(conn, admin, user):
    ana = lists.add(conn, user, "person", "Ana")

    first = held(conn, user, ana, "one")

    assert balance(conn, user, first).direction == "held"
    assert held(conn, user, ana, "two") == first
    assert admin.execute("SELECT count(*) FROM item WHERE user_id = %s", [user]).fetchone()[0] == 1


def test_the_same_key_gives_the_same_item(conn, user):
    ana = lists.add(conn, user, "person", "Ana")

    assert held(conn, user, ana, "one") == held(conn, user, ana, "one")


def test_an_item_of_that_key_that_no_longer_keeps_the_money_gives_none(conn, user):
    ana = lists.add(conn, user, "person", "Ana")
    item_id = held(conn, user, ana, "one")
    with as_user(conn, user):
        ledger.remove_money_in(conn, user, item_id, NOW)

    assert held(conn, user, ana, "one") is None
