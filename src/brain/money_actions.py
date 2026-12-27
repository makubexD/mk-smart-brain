"""The rules of an item's money that the bot and the API share. It words nothing."""

import uuid
from datetime import datetime
from decimal import Decimal

import psycopg

from brain import callbacks, follow_up_store, items, ledger, lists, states, views
from brain.errors import AlreadyReversed, HeldOpen, NotFound, NotReversible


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


def reverse_shown_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    entry_id: uuid.UUID,
    at: datetime,
    request_key: str,
    *,
    see_private: bool = True,
) -> None:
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
    ledger.reverse_in(conn, user_id, entry_id, at, request_key)
