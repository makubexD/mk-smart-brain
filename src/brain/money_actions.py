"""The rules of an item's money that the bot and the API share. It words only the title of the item it makes."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

import psycopg

from brain import callbacks, follow_up_store, items, ledger, lists, states, views
from brain.errors import AlreadyReversed, BalanceChanged, HeldOpen, NotFound, NotReversible, Refused
from brain.texts import texts

texts.declare("money.held_title", "name")

# The entries that can ask for more than there is.
ABOVE_ENTRIES = ("repayment", "write_off", "adjustment_down")


@dataclass(frozen=True)
class Summary:
    sums: dict[tuple[str, str], Decimal] = field(repr=False)  # by direction and currency
    missing: list[uuid.UUID]  # the items with no amount, the oldest first


@dataclass(frozen=True)
class HeldBalance:
    item_id: uuid.UUID
    name: str = field(repr=False)  # the person's, else the item's title
    currency: str
    outstanding: Decimal = field(repr=False)
    missing: bool  # as in `ledger.Balance`


def summary_in(conn: psycopg.Connection, user_id: uuid.UUID, *, see_private: bool = True) -> Summary:
    """What the user owes, is owed and has advanced. Held money is not the user's, so it is not in it."""
    totals = ledger.totals_in(conn, user_id, see_private=see_private)
    balances = ledger.open_balances_in(conn, user_id, see_private=see_private)
    held = {row.item_id for row in balances if row.direction == "held"}
    # An advance returned in full stays open at zero; it is not money pending.
    sums = {key: amount for key, amount in totals.sums.items() if key[0] != "held" and amount}
    return Summary(sums, [item_id for item_id in totals.missing if item_id not in held])


def held_in(conn: psycopg.Connection, user_id: uuid.UUID, *, see_private: bool = True) -> list[HeldBalance]:
    """The money kept for others, an item a row, the oldest first."""
    balances = ledger.open_balances_in(conn, user_id, see_private=see_private)
    held = [row for row in balances if row.direction == "held"]
    # A money item has one counterparty at most.
    query = (
        "SELECT i.id, coalesce(p.name, i.title) FROM item AS i"
        " LEFT JOIN item_person AS ip"
        " ON ip.user_id = i.user_id AND ip.item_id = i.id AND ip.role = 'counterparty'"
        " LEFT JOIN person AS p ON p.user_id = ip.user_id AND p.id = ip.person_id"
        " WHERE i.user_id = %s AND i.id = ANY(%s)"
    )
    names = dict(conn.execute(query, [user_id, [row.item_id for row in held]]).fetchall())
    return [HeldBalance(row.item_id, names[row.item_id], row.currency, row.outstanding, row.missing) for row in held]


def offered_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    """Whether the view has «Dinero»: an item that repeats from when it is done can have no record."""
    if ledger.has_money_in(conn, user_id, item_id):
        return True
    repeat = follow_up_store.repeat_of(conn, user_id, item_id)
    return repeat is None or repeat.repeat_from != "done"


def fields_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> dict[str, bool]:
    """The amounts the item's record takes beside its entries, and whether each is set."""
    if not ledger.has_money_in(conn, user_id, item_id):
        return {}
    record = ledger.balance_in(conn, user_id, item_id)
    total, usual = callbacks.FIELDS
    fields = {}
    if record.direction == "advance":
        fields[total] = record.agreed_total is not None
    if follow_up_store.repeat_of(conn, user_id, item_id):
        fields[usual] = record.usual_amount is not None
    return fields


def set_field_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    field: str,
    amount: Decimal | None,
    currency: str | None = None,
) -> None:
    """None removes it. ValueError for an amount in a currency that is not the record's."""
    record = ledger.balance_in(conn, user_id, item_id)
    if currency not in (None, record.currency):
        raise ValueError("an amount in another currency")
    if field == callbacks.FIELDS[0]:
        # With no currency the record keeps its own.
        ledger.set_money_in(conn, user_id, item_id, at, record.direction, agreed_total=amount)
    else:
        ledger.set_usual_amount_in(conn, user_id, item_id, at, amount)


def put_record_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    direction: str,
    currency: str | None,
    amounts: Mapping[str, Decimal | None],
) -> None:
    """Add the item's money record or change it, then set `amounts`, by field. With no currency a record keeps its
    own, and a new one takes the default.
    """
    if not ledger.has_money_in(conn, user_id, item_id):
        ledger.set_money_in(conn, user_id, item_id, at, direction, currency)
    else:
        record = ledger.balance_in(conn, user_id, item_id)
        currency = currency or record.currency
        if direction != record.direction and currency != record.currency:
            # In two steps, the pair the person holds would be checked in the old currency.
            ledger.set_money_in(conn, user_id, item_id, at, direction, currency)
        else:
            change_direction_in(conn, user_id, item_id, at, direction)
            change_currency_in(conn, user_id, item_id, at, currency)
    taken = fields_in(conn, user_id, item_id)
    for name, amount in amounts.items():
        if name not in taken:
            raise Refused("field_not_taken")
        set_field_in(conn, user_id, item_id, at, name, amount)


def remove_record_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime) -> None:
    """Remove the item's money record. An item with any entry, reversed ones included, keeps it."""
    if not ledger.has_money_in(conn, user_id, item_id):
        raise Refused("no_money")
    if not ledger.changeable_in(conn, user_id, item_id).removable:
        raise Refused("has_entries")
    ledger.remove_money_in(conn, user_id, item_id, at)


def held_title_in(conn: psycopg.Connection, user_id: uuid.UUID, person_id: uuid.UUID) -> str:
    """The title of the item that keeps the person's money."""
    people = lists.entries_in(conn, user_id, "person", archived=True)
    [name] = [entry.name for entry in people if entry.id == person_id]
    return texts.render("money.held_title", name=name)


def held_item_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    person_id: uuid.UUID,
    request_key: str,
    title: str,
    *,
    see_private: bool = True,
) -> uuid.UUID | None:
    """The item that keeps the person's money in the default currency: the open one, or a new one.

    The same `request_key` gives the same item. None when the item it made no longer keeps their money. Without
    `see_private`, a private holder is `HeldOpen(None)`, and a private item of the key, or a person only private
    items use, is `NotFound`.
    """
    if not see_private:
        lists.require_visible_entry_in(conn, user_id, "person", person_id)
    try:
        # The ledger's pair check says who already holds it: the item made for that is rolled back.
        with states.hiding_holder(conn, user_id, see_private), conn.transaction():
            people = [(person_id, "counterparty")]
            created = items.create_in(conn, user_id, at, title, people=people, source_key=request_key)
            if created.new:
                ledger.set_money_in(conn, user_id, created.item_id, at, "held")
            else:
                states.require_visible_in(conn, user_id, created.item_id, see_private)
                if not _keeps_in(conn, user_id, created.item_id, person_id):
                    return None
    except HeldOpen as held:
        if held.item_id is None:
            raise
        return held.item_id
    return created.item_id


def _keeps_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, person_id: uuid.UUID) -> bool:
    """Whether the item is open `held` money of the person."""
    item = views.item_in(conn, user_id, item_id)
    return (
        item.state == "open"
        and ledger.has_money_in(conn, user_id, item_id)
        and ledger.balance_in(conn, user_id, item_id).direction == "held"
        and (person_id, "counterparty") in item.people
    )


def change_direction_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, direction: str
) -> None:
    """The same direction writes nothing."""
    # Setting every field again would drop the total of an advance.
    if direction != ledger.balance_in(conn, user_id, item_id).direction:
        ledger.set_money_in(conn, user_id, item_id, at, direction)


def change_currency_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, currency: str
) -> None:
    """The same currency writes nothing, and an advance keeps its total."""
    record = ledger.balance_in(conn, user_id, item_id)
    if currency != record.currency:
        ledger.set_money_in(conn, user_id, item_id, at, record.direction, currency, record.agreed_total)


def pay_above_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    entry_type: str,
    amount: Decimal,
    revision: int,
    raising: bool,
    request_key: str,
) -> ledger.Recorded:
    """The answer to an entry above what is left: `raising` raises the debt and pays `amount`, else only what is left
    is recorded. `revision` is the one the user saw. BalanceChanged if an entry was written or reversed since.
    """
    if entry_type not in ABOVE_ENTRIES:
        raise ValueError("this entry cannot be above what is left")
    states.require_open(conn, user_id, item_id)
    record = ledger.balance_in(conn, user_id, item_id)
    left = record.outstanding
    if ledger.revision_in(conn, user_id, item_id) != revision:
        raise BalanceChanged(left, record.currency)
    if amount <= left:
        raise ValueError("the amount is not above what is left")
    if raising:
        if entry_type != "repayment":
            raise ValueError("only a payment raises a debt")
        return ledger.pay_above_in(conn, user_id, item_id, at, amount, request_key)
    if not left:
        raise ValueError("nothing is left")
    return ledger.record_in(conn, user_id, item_id, at, entry_type, left, request_key)


def reverse_shown_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    entry_id: uuid.UUID,
    at: datetime,
    request_key: str,
    *,
    see_private: bool = True,
) -> ledger.Recorded:
    """Reverse an entry the item's history shows. AboveBalance passes through."""
    if not see_private:
        states.lock_item(conn, user_id, item_id)
    states.require_visible_in(conn, user_id, item_id, see_private)
    entry = next((each for each in ledger.history_in(conn, user_id, item_id) if each.id == entry_id), None)
    if entry is None or entry.entry_type == "reversal":
        raise NotFound
    if entry.reversed:
        raise AlreadyReversed
    if not ledger.reversible_in(conn, user_id, item_id):
        raise NotReversible
    return ledger.reverse_in(conn, user_id, entry_id, at, request_key)
