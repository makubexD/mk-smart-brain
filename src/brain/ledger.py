"""Money on an item (spec-ledger.md). The database functions make every change.

Every operation is a pair: `name` opens the user's transaction and `name_in` works inside one.
"""

import re
import uuid
from decimal import Decimal

from brain import settings
from brain.db.session import as_user, require_user
from brain.errors import refusals
from brain.items import changing

DIRECTIONS = ("owe", "owed", "held", "advance")
# What `numeric(18,4)` holds is below this.
_TOO_LARGE = 10**14


def _is_currency(code):
    return re.fullmatch("[A-Z]{3}", code) is not None


settings.registry.declare(settings.Setting("default_currency", "str", "PEN", "ledger", validate=_is_currency))


def set_money(conn, user_id, item_id, at, direction, currency=None, agreed_total=None):
    with as_user(conn, user_id):
        set_money_in(conn, user_id, item_id, at, direction, currency, agreed_total)


def set_money_in(conn, user_id, item_id, at, direction, currency=None, agreed_total=None):
    """Add the money record, or set every field of it. With no currency a record keeps its own."""
    if direction not in DIRECTIONS:
        raise ValueError(f"the direction is one of: {', '.join(DIRECTIONS)}")
    if currency is not None:
        _check_currency(currency)
    if agreed_total is not None:
        _check_amount(agreed_total)
        if direction != "advance":
            raise ValueError("only an advance has an agreed total")
    with changing(conn, user_id, at, item_id):
        if currency is None:
            currency = _currency(conn, user_id, item_id)
        with refusals(conn, user_id, item_id):
            query = "SELECT set_money(%s, %s, %s, %s, %s::numeric)"
            conn.execute(query, [item_id, uuid.uuid4(), direction, currency, agreed_total])


def remove_money(conn, user_id, item_id, at):
    with as_user(conn, user_id):
        return remove_money_in(conn, user_id, item_id, at)


def remove_money_in(conn, user_id, item_id, at):
    """Whether there was a record. Only an item with no entry at all loses it."""
    require_user(conn, user_id)
    with changing(conn, user_id, at, item_id), refusals(conn, user_id, item_id):
        return conn.execute("SELECT remove_money(%s)", [item_id]).fetchone()[0]


def _currency(conn, user_id, item_id):
    """The record's currency, or the user's default for a new record."""
    query = "SELECT currency FROM money WHERE user_id = %s AND item_id = %s"
    row = conn.execute(query, [user_id, item_id]).fetchone()
    return row[0] if row else settings.registry.value(conn, user_id, "default_currency")


def _check_currency(currency):
    if not isinstance(currency, str) or not _is_currency(currency):
        raise ValueError("a currency is three capital letters")


def _check_amount(amount):
    # An exact type: a float is not exact, and bool is a subclass of int.
    if type(amount) not in (int, Decimal) or not Decimal(amount).is_finite():
        raise ValueError("an amount is an int or a Decimal")
    if not 0 < amount < _TOO_LARGE or Decimal(amount) % Decimal("0.01"):
        raise ValueError("an amount is above zero, below 10^14 and has at most two decimals")
