"""The rules of an item's money (spec-money.md sections 4 and 5)."""

from decimal import Decimal

import pytest

from brain import ledger, lists, money_actions, states
from brain.db.session import as_user
from brain.errors import AlreadyReversed, NotFound, NotReversible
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


def entries_of(conn, user, item_id):
    with as_user(conn, user):
        return ledger.history_in(conn, user, item_id)


def reverse(conn, user, item_id, entry_id, key="rev"):
    with as_user(conn, user):
        money_actions.reverse_shown_in(conn, user, item_id, entry_id, NOW, key)


def lent(conn, user):
    item_id = money(conn, user)
    ledger.record(conn, user, item_id, NOW, "principal", Decimal(50), f"loan:{item_id}")
    return item_id, entries_of(conn, user, item_id)[0].id


def test_an_entry_is_reversed(conn, user):
    item_id, entry_id = lent(conn, user)

    reverse(conn, user, item_id, entry_id)

    assert balance(conn, user, item_id).outstanding == 0


def test_an_entry_of_another_item_or_a_reversal_is_not_found(conn, user):
    item_id, entry_id = lent(conn, user)
    other_id, _ = lent(conn, user)
    reverse(conn, user, item_id, entry_id)
    reversal_id = next(each.id for each in entries_of(conn, user, item_id) if each.entry_type == "reversal")

    with pytest.raises(NotFound):
        reverse(conn, user, other_id, entry_id, "again")
    with pytest.raises(NotFound):
        reverse(conn, user, item_id, reversal_id, "again")


def test_a_second_reversal_is_refused(conn, user):
    item_id, entry_id = lent(conn, user)
    reverse(conn, user, item_id, entry_id)

    with pytest.raises(AlreadyReversed):
        reverse(conn, user, item_id, entry_id, "again")


def test_an_item_that_takes_no_reversal_is_refused(conn, user):
    item_id, entry_id = lent(conn, user)
    states.drop(conn, user, item_id, NOW)

    with pytest.raises(NotReversible):
        reverse(conn, user, item_id, entry_id)


def test_the_summary_leaves_out_held_money_and_zero_sums(conn, user):
    money(conn, user, "held")
    unknown = money(conn, user, "owe")
    returned = money(conn, user, "advance")
    ledger.record(conn, user, returned, NOW, "principal", Decimal(5), "in")
    ledger.record(conn, user, returned, NOW, "repayment", Decimal(5), "out")

    with as_user(conn, user):
        summary = money_actions.summary_in(conn, user)

    assert summary == money_actions.Summary({}, [unknown])


def test_held_money_is_named_by_its_person_else_its_title(conn, user):
    person = lists.add(conn, user, "person", "Ana")
    theirs = create(conn, user, people=[(person, "counterparty")])
    nobody = create(conn, user, is_private=True)
    for item_id in (theirs, nobody):
        ledger.set_money(conn, user, item_id, NOW, "held", "PEN")

    with as_user(conn, user):
        seen = money_actions.held_in(conn, user)
        public = money_actions.held_in(conn, user, see_private=False)

    assert {row.item_id: (row.name, row.missing) for row in seen} == {theirs: ("Ana", True), nobody: ("Foco", True)}
    assert [row.item_id for row in public] == [theirs]
