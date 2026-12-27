"""Money on an item (spec-ledger.md). The database functions make every change.

`done`, `drop` and their undo are what command, button, API and tool call for every item, with money or not.

Every operation is a pair: `name` opens the user's transaction and `name_in` works inside one.
"""

import re
import uuid
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import psycopg

from brain import follow_up_store, occurrences, outbox_store, settings, states
from brain.clock import require_aware
from brain.db.session import as_user, require_user
from brain.errors import BalanceChanged, HasBalance, NotFound, refusals
from brain.items import changing
from brain.lists import MAX_NAME, check_text

DIRECTIONS = ("owe", "owed", "held", "advance")
# What `numeric(18,4)` holds is below this.
_TOO_LARGE = 10**14
# Request keys this module and the database build. A caller's key starts with none of them.
_RESERVED = ("ledger:", "fix:", "rest:", "undo:")
# The entry that records or forgives the rest of a balance.
_REST = {"paid": "repayment", "forgive": "write_off"}


@dataclass(frozen=True)
class Recorded:
    entry_id: uuid.UUID
    new: bool  # False when the same request had already been made
    completion_id: uuid.UUID | None  # the completion this entry caused, for the notice with undo
    reopened: bool


@dataclass(frozen=True)
class Entry:
    id: uuid.UUID
    entry_type: str
    amount: Decimal = field(repr=False)
    currency: str
    occurred_on: date
    recorded_at: datetime
    reverses_entry_id: uuid.UUID | None
    reversed: bool


@dataclass(frozen=True)
class Changeable:
    """What of a money record can still change, as `set_money` and `remove_money` decide it."""

    direction: bool
    currency: bool
    removable: bool


@dataclass(frozen=True)
class Dropped:
    state: str  # "dropped", or "done" when forgiving the balance closed the item
    completion_id: uuid.UUID | None  # for the undo notice of a "done"
    released: tuple[uuid.UUID, ...] = ()  # the items that waited for a dropped one


@dataclass(frozen=True)
class Balance:
    direction: str
    currency: str
    outstanding: Decimal = field(repr=False)
    missing: bool  # there is no live entry, so the amount is unknown rather than zero
    agreed_total: Decimal | None = field(repr=False)
    left_to_pay: Decimal | None = field(repr=False)  # only with an agreed total
    usual_amount: Decimal | None = field(default=None, repr=False)  # of a repeating bill


@dataclass(frozen=True)
class Totals:
    sums: dict = field(repr=False)  # {(direction, currency): Decimal}
    missing: list  # ids of the items with no amount, which no sum includes


@dataclass(frozen=True)
class OpenBalance:
    item_id: uuid.UUID
    direction: str
    currency: str
    outstanding: Decimal = field(repr=False)
    missing: bool  # as in `Balance`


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
        principal = None
        previous = _currency_of(conn, user_id, item_id)
        if currency is None:
            currency = previous or settings.registry.value(conn, user_id, "default_currency")
        else:
            principal = _principal_to_rewrite(conn, user_id, item_id, direction, currency)
        if principal:
            entry_id, amount, occurred_on = principal
            _reverse(conn, user_id, item_id, entry_id, at, f"fix:reverse:{entry_id}", _today(conn, user_id, at))
        with refusals(conn, user_id, item_id):
            query = "SELECT set_money(%s, %s, %s, %s, %s::numeric)"
            conn.execute(query, [item_id, uuid.uuid4(), direction, currency, agreed_total])
            # An amount in the old currency says nothing in the new one.
            if previous and previous != currency:
                _set_usual_amount(conn, item_id, None)
        if principal:
            key = f"fix:principal:{entry_id}"
            _record(conn, user_id, item_id, at, "principal", amount, key, currency, occurred_on)


def remove_money(conn, user_id, item_id, at):
    with as_user(conn, user_id):
        return remove_money_in(conn, user_id, item_id, at)


def remove_money_in(conn, user_id, item_id, at):
    """Whether there was a record. Only an item with no entry at all loses it."""
    require_user(conn, user_id)
    with changing(conn, user_id, at, item_id), refusals(conn, user_id, item_id):
        return conn.execute("SELECT remove_money(%s)", [item_id]).fetchone()[0]


def set_usual_amount(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, amount: Decimal | int | None
) -> bool:
    with as_user(conn, user_id):
        return set_usual_amount_in(conn, user_id, item_id, at, amount)


def set_usual_amount_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, amount: Decimal | int | None
) -> bool:
    """What a repeating bill usually costs, to prefill its payment. None clears it."""
    if amount is not None:
        _check_amount(amount)
    require_user(conn, user_id)
    with changing(conn, user_id, at, item_id), refusals(conn, user_id, item_id):
        return _set_usual_amount(conn, item_id, amount)


def _set_usual_amount(conn: psycopg.Connection, item_id: uuid.UUID, amount: Decimal | int | None) -> bool:
    return conn.execute("SELECT set_usual_amount(%s, %s::numeric)", [item_id, amount]).fetchone()[0]


def record(conn, user_id, item_id, at, entry_type, amount, request_key, currency=None, occurred_on=None):
    with as_user(conn, user_id):
        return record_in(conn, user_id, item_id, at, entry_type, amount, request_key, currency, occurred_on)


def record_in(conn, user_id, item_id, at, entry_type, amount, request_key, currency=None, occurred_on=None):
    """With no currency, the record's. `occurred_on` is the user's day of `at`, or an earlier one."""
    require_aware(at)
    _check_key(request_key)
    if not isinstance(entry_type, str):
        raise ValueError("the entry type is a word")
    _check_amount(amount)
    if currency is not None:
        _check_currency(currency)
    require_user(conn, user_id)
    today = _today(conn, user_id, at)
    if occurred_on is None:
        occurred_on = today
    # An exact type: datetime is a subclass of date.
    if type(occurred_on) is not date or occurred_on > today:
        raise ValueError("the day it happened is a day, not after today")
    with _responding(conn, user_id, at, item_id, request_key):
        record_currency = _record_currency(conn, user_id, item_id)
        currency = currency or record_currency
        occurrence = closing = None
        if entry_type == "occurrence_payment":
            occurrence = occurrences.occurrence_of(conn, user_id, item_id)
        if occurrence:
            closing = states.closing_of(conn, user_id, item_id, occurrence, occurred_on, today)
        recorded = _record(conn, user_id, item_id, at, entry_type, amount, request_key, currency, occurred_on, closing)
        if occurrence and recorded.new:
            states.note_done(conn, user_id, at, item_id, occurrence, closing, occurred_on)
    if recorded.reopened:
        outbox_store.mark_stale(conn, user_id, [item_id], at)
    return recorded


def pay_above_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    amount: Decimal,
    request_key: str,
) -> Recorded:
    """A payment above the balance of a debt: it is raised by the difference, then paid, both or neither. The raise
    has the key `<request_key>:up`. A repeated request writes nothing.
    """
    _check_amount(amount)
    require_user(conn, user_id)
    with conn.transaction():
        states.lock_item(conn, user_id, item_id)
        if paid := _entry_by_key(conn, user_id, request_key):
            return Recorded(paid[0], False, None, False)
        direction, _, outstanding = _balance(conn, user_id, item_id)
        if direction not in ("owe", "owed") or amount <= outstanding:
            raise ValueError("only a payment above the balance of a debt raises it")
        # With no live principal the amount is unknown, not zero.
        if "repayment" not in entry_types_in(conn, user_id, item_id):
            raise ValueError("the amount of the debt is missing")
        raise_key = f"{request_key}:up"
        record_in(conn, user_id, item_id, at, "adjustment_up", amount - outstanding, raise_key)
        return record_in(conn, user_id, item_id, at, "repayment", amount, request_key)


def keyed_entry_in(conn: psycopg.Connection, user_id: uuid.UUID, request_key: str) -> tuple[str, Decimal] | None:
    """(type, amount) of the user's entry with this request key, or None."""
    require_user(conn, user_id)
    query = "SELECT entry_type, amount FROM ledger_entry WHERE user_id = %s AND request_key = %s"
    return conn.execute(query, [user_id, request_key]).fetchone()


def keyed_completion_in(
    conn: psycopg.Connection, user_id: uuid.UUID, entry_key: str
) -> tuple[uuid.UUID, uuid.UUID] | None:
    """(id, item) of the completion the user's entry with this request key made, undone or not."""
    require_user(conn, user_id)
    return _completion_by_key(conn, user_id, f"ledger:{entry_key}")


def reverse(conn, user_id, entry_id, at, request_key):
    with as_user(conn, user_id):
        return reverse_in(conn, user_id, entry_id, at, request_key)


def reverse_in(conn, user_id, entry_id, at, request_key):
    require_aware(at)
    _check_key(request_key)
    item_id = item_of_entry_in(conn, user_id, entry_id)
    with _responding(conn, user_id, at, item_id, request_key):
        payment = _live_payment(conn, user_id, entry_id)
        recorded = _reverse(conn, user_id, item_id, entry_id, at, request_key, _today(conn, user_id, at))
    if recorded.reopened or payment:
        outbox_store.mark_stale(conn, user_id, [item_id], at)
    return recorded


def item_of_entry_in(conn: psycopg.Connection, user_id: uuid.UUID, entry_id: uuid.UUID) -> uuid.UUID:
    require_user(conn, user_id)
    query = "SELECT item_id FROM ledger_entry WHERE user_id = %s AND id = %s"
    row = conn.execute(query, [user_id, entry_id]).fetchone()
    if not row:
        raise NotFound
    return row[0]


@contextmanager
def _responding(conn, user_id, at, item_id, request_key):
    """`items.changing` for a new entry. A repeated request is no new response to the item's reminders."""
    with conn.transaction():
        states.lock_item(conn, user_id, item_id)
        with nullcontext() if _entry_by_key(conn, user_id, request_key) else changing(conn, user_id, at, item_id):
            yield


def done(conn, user_id, item_id, request_key, at, done_on=None, rest=None, seen: int | None = None):
    with as_user(conn, user_id):
        return done_in(conn, user_id, item_id, request_key, at, done_on, rest, seen)


def done_in(conn, user_id, item_id, request_key, at, done_on=None, rest=None, seen: int | None = None):
    """`states.done_in`, asking first what happens to a balance: `rest` is "paid" or "forgive". `seen` is the
    revision of the entries the user was shown; a rest of any other balance is refused.
    """
    require_aware(at)
    _check_key(request_key)
    require_user(conn, user_id)
    with conn.transaction():
        states.lock_item(conn, user_id, item_id)
        today = _today(conn, user_id, at)
        if done_on is None:
            done_on = today
        if type(done_on) is not date or done_on > today:
            raise ValueError("the day it was done is a day, not after today")

        key = f"rest:{request_key}"
        entry = _entry_by_key(conn, user_id, key)
        completion = _completion_by_key(conn, user_id, request_key, f"ledger:{key}")
        if entry and (entry[1] != item_id or entry[2] != _REST.get(rest) or not completion):
            raise ValueError("the request key was used for something else")
        if completion:
            if completion[1] != item_id:
                raise ValueError("the request key belongs to another item")
            return states.Done(completion[0], False)
        if _state(conn, user_id, item_id) != "open":
            return None

        if rest is not None and rest not in _REST:
            raise ValueError("the rest is paid or forgiven")
        direction, currency, left = _balance(conn, user_id, item_id)
        # An advance is closed when what it paid for is delivered, whatever was given.
        due = left > 0 and direction != "advance"
        if rest is None:
            if due:
                raise HasBalance(left, currency)
        elif not due or (rest == "forgive" and direction == "held"):
            raise ValueError("there is no rest to record that way")
        else:
            _check_seen(conn, user_id, item_id, seen, left, currency)
            recorded = _record(conn, user_id, item_id, at, _REST[rest], left, key, currency, done_on)
            if recorded.completion_id:
                follow_up_store.complete_in(conn, user_id, at, item_id)
                return states.Done(recorded.completion_id, True)
        return states.done_in(conn, user_id, item_id, request_key, at, done_on)


def drop(conn, user_id, item_id, request_key, at, balance=None, seen: int | None = None, *, see_private=True):
    with as_user(conn, user_id):
        return drop_in(conn, user_id, item_id, request_key, at, balance, seen, see_private=see_private)


def drop_in(conn, user_id, item_id, request_key, at, balance=None, seen: int | None = None, *, see_private=True):
    """`states.drop_in`, asking first what happens to a balance: `balance` is "keep" or "forgive". `seen` is as
    in `done_in`, for "forgive".
    """
    require_aware(at)
    _check_key(request_key)
    require_user(conn, user_id)
    with conn.transaction():
        follow_up_store.lock_waits(conn, user_id)
        states.lock_items(conn, user_id, [item_id, *follow_up_store.waiting_on(conn, user_id, item_id)])
        states.require_visible_in(conn, user_id, item_id, see_private)
        key = f"rest:{request_key}"
        entry = _entry_by_key(conn, user_id, key)
        if entry:
            # A repayment, or a completion with the plain key, is what `done` writes.
            if entry[1] != item_id or entry[2] != "write_off" or _completion_by_key(conn, user_id, request_key):
                raise ValueError("the request key was used for something else")
            completion = _completion_by_key(conn, user_id, f"ledger:{key}")
            return Dropped("done", completion[0]) if completion else Dropped("dropped", None)
        if _state(conn, user_id, item_id) != "open":
            return None

        if balance not in (None, "keep", "forgive"):
            raise ValueError("the balance is kept or forgiven")
        direction, currency, left = _balance(conn, user_id, item_id)
        due = left > 0 and direction != "advance"
        if balance is None:
            if due:
                raise HasBalance(left, currency)
        elif not due or (balance == "forgive" and direction == "held"):
            raise ValueError("there is no balance to treat that way")
        if balance == "forgive":
            _check_seen(conn, user_id, item_id, seen, left, currency)
            # Refused now, or a retry of this drop would be taken for a `done`.
            if _completion_by_key(conn, user_id, request_key):
                raise ValueError("the request key was used for something else")
            today = _today(conn, user_id, at)
            recorded = _record(conn, user_id, item_id, at, "write_off", left, key, currency, today)
            if recorded.completion_id:
                follow_up_store.respond_in(conn, user_id, at, [item_id])
                return Dropped("done", recorded.completion_id)
        dropped = states.drop_in(conn, user_id, item_id, at, see_private=see_private)
        return Dropped("dropped", None, dropped.released)


def _check_seen(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, seen: int | None, left: Decimal, currency: str
) -> None:
    """Under the item's lock. With no `seen`, nothing was shown."""
    if seen is not None and seen != revision_in(conn, user_id, item_id):
        raise BalanceChanged(left, currency)


def undo_done(conn, user_id, item_id, completion_id, at):
    with as_user(conn, user_id):
        return undo_done_in(conn, user_id, item_id, completion_id, at)


def undo_done_in(conn, user_id, item_id, completion_id, at):
    """Whether it changed. The entry that closed the item, or was written to close it, is reversed."""
    require_aware(at)
    require_user(conn, user_id)
    with conn.transaction():
        states.lock_item(conn, user_id, item_id)
        query = "SELECT request_key, undone_at FROM completion WHERE user_id = %s AND id = %s AND item_id = %s"
        row = conn.execute(query, [user_id, completion_id, item_id]).fetchone()
        if not row:
            raise NotFound
        key, undone_at = row
        if key.startswith("ledger:") and undone_at is None:
            entry = _entry_by_key(conn, user_id, key.removeprefix("ledger:"))
            if entry and not entry[3]:
                # Reversing it reopens the item.
                _reverse(conn, user_id, item_id, entry[0], at, f"undo:{completion_id}", _today(conn, user_id, at))
                states.touch(conn, user_id, [item_id], at)
                follow_up_store.respond_in(conn, user_id, at, [item_id])
                outbox_store.mark_stale(conn, user_id, [item_id], at)
                return True
        if not states.undo_done_in(conn, user_id, item_id, completion_id, at):
            return False
        entry = _entry_by_key(conn, user_id, f"rest:{key}")
        if entry and entry[1] == item_id and not entry[3]:
            _reverse(conn, user_id, item_id, entry[0], at, f"undo:{completion_id}", _today(conn, user_id, at))
        return True


def undo_drop(conn, user_id, item_id, at):
    with as_user(conn, user_id):
        return undo_drop_in(conn, user_id, item_id, at)


def undo_drop_in(conn, user_id, item_id, at):
    """Whether it changed. What the drop forgave is owed again."""
    require_aware(at)
    require_user(conn, user_id)
    with conn.transaction():
        states.lock_item(conn, user_id, item_id)
        query = "SELECT closed_at FROM item WHERE user_id = %s AND id = %s"
        closed_at = conn.execute(query, [user_id, item_id]).fetchone()[0]
        if not states.undo_drop_in(conn, user_id, item_id, at):
            return False
        # A forgiving drop writes its entry at the instant it closes the item.
        query = (
            "SELECT e.id FROM ledger_entry AS e WHERE e.user_id = %s AND e.item_id = %s AND e.recorded_at = %s"
            " AND starts_with(e.request_key, 'rest:') AND NOT EXISTS"
            " (SELECT FROM ledger_entry AS r WHERE r.user_id = e.user_id AND r.reverses_entry_id = e.id)"
        )
        row = conn.execute(query, [user_id, item_id, closed_at]).fetchone()
        if row:
            _reverse(conn, user_id, item_id, row[0], at, f"undo:{row[0]}", _today(conn, user_id, at))
        return True


def history(conn, user_id, item_id, *, see_private=True):
    with as_user(conn, user_id):
        return history_in(conn, user_id, item_id, see_private=see_private)


def history_in(conn, user_id, item_id, *, see_private=True):
    """The entries of an item, the oldest first."""
    require_user(conn, user_id)
    _require_item(conn, user_id, item_id, see_private)
    _record_currency(conn, user_id, item_id)
    # Some writes make two entries at one instant: a currency fix reverses before it rewrites, and a payment above
    # the balance raises the debt before it pays.
    query = (
        "SELECT e.id, e.entry_type, e.amount, e.currency, e.occurred_on, e.recorded_at, e.reverses_entry_id,"
        " EXISTS (SELECT FROM ledger_entry AS r WHERE r.user_id = e.user_id AND r.reverses_entry_id = e.id)"
        " FROM ledger_entry AS e WHERE e.user_id = %s AND e.item_id = %s"
        " ORDER BY e.recorded_at, CASE WHEN e.entry_type = 'reversal' THEN 0"
        " WHEN e.entry_type IN ('principal', 'adjustment_up') THEN 1 ELSE 2 END, e.id"
    )
    return [Entry(*row) for row in conn.execute(query, [user_id, item_id])]


def changeable_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> Changeable:
    entries = history_in(conn, user_id, item_id)
    live = [each.entry_type for each in entries if each.entry_type != "reversal" and not each.reversed]
    # A single principal is rewritten in the new currency. A reversed entry still keeps the record.
    return Changeable(direction=not live, currency=live in ([], ["principal"]), removable=not entries)


def reversible_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    """Whether the user can reverse the item's entries. A done item only when an entry closed it, as the reversal then
    opens it: any other would get its money back while closed.
    """
    require_user(conn, user_id)
    state = _state(conn, user_id, item_id)
    if state != "done":
        return state == "open"
    query = (
        "SELECT starts_with(request_key, 'ledger:') FROM completion"
        " WHERE user_id = %s AND item_id = %s AND undone_at IS NULL ORDER BY recorded_at DESC LIMIT 1"
    )
    latest = conn.execute(query, [user_id, item_id]).fetchone()
    return latest is not None and latest[0]


def entry_types_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> tuple[str, ...]:
    """What an entry typed by the user can be, on the item as it is. A repeating item takes only the payment of one of
    its dates. With no live principal the amount is missing, so only that one says it.
    """
    if not has_money_in(conn, user_id, item_id) or occurrences.occurrence_of(conn, user_id, item_id):
        return ()
    entries = history_in(conn, user_id, item_id)
    if not any(each.entry_type == "principal" and not each.reversed for each in entries):
        return ("principal",)
    if balance_in(conn, user_id, item_id).direction in ("owe", "owed"):
        return ("principal", "repayment", "adjustment_up", "adjustment_down", "write_off")
    return ("principal", "repayment")


def revision_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> int:
    """How many entries the item has. None is ever removed, so this only grows."""
    require_user(conn, user_id)
    query = "SELECT count(*) FROM ledger_entry WHERE user_id = %s AND item_id = %s"
    return conn.execute(query, [user_id, item_id]).fetchone()[0]


def balance(conn, user_id, item_id, *, see_private=True):
    with as_user(conn, user_id):
        return balance_in(conn, user_id, item_id, see_private=see_private)


def has_money_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    require_user(conn, user_id)
    query = "SELECT 1 FROM money WHERE user_id = %s AND item_id = %s"
    return conn.execute(query, [user_id, item_id]).fetchone() is not None


def balance_in(conn, user_id, item_id, *, see_private=True):
    require_user(conn, user_id)
    _require_item(conn, user_id, item_id, see_private)
    query = (
        "SELECT b.direction, b.currency, b.outstanding, b.missing, m.agreed_total, m.usual_amount"
        " FROM item_balance AS b JOIN money AS m ON m.user_id = b.user_id AND m.item_id = b.item_id"
        " WHERE b.user_id = %s AND b.item_id = %s"
    )
    row = conn.execute(query, [user_id, item_id]).fetchone()
    if not row:
        raise ValueError("the item has no money")
    total = row[4]
    # An advance paid above its total has nothing left to pay.
    return Balance(*row[:5], None if total is None else max(total - row[2], Decimal(0)), row[5])


def totals(conn, user_id, person_id=None, project_id=None, *, see_private=True):
    with as_user(conn, user_id):
        return totals_in(conn, user_id, person_id, project_id, see_private=see_private)


def totals_in(conn, user_id, person_id=None, project_id=None, *, see_private=True):
    """The open money items by direction and currency, repeating ones left out. A person is the counterparty."""
    require_user(conn, user_id)
    sums, missing = {}, []
    # A repeating bill has no balance: each payment closes one month of it.
    found = _open_money(conn, user_id, person_id, project_id, repeating=False, see_private=see_private)
    for item_id, direction, currency, outstanding, unknown in found:
        if unknown:
            missing.append(item_id)
        else:
            sums[direction, currency] = sums.get((direction, currency), 0) + outstanding
    return Totals(sums, missing)


def open_balances(conn: psycopg.Connection, user_id: uuid.UUID, *, see_private: bool = True) -> list[OpenBalance]:
    with as_user(conn, user_id):
        return open_balances_in(conn, user_id, see_private=see_private)


def open_balances_in(conn: psycopg.Connection, user_id: uuid.UUID, *, see_private: bool = True) -> list[OpenBalance]:
    """The open money items with what each one holds, repeating ones left out, the oldest first."""
    require_user(conn, user_id)
    found = _open_money(conn, user_id, repeating=False, see_private=see_private)
    return [OpenBalance(*row) for row in found]


def open_with(conn, user_id, person_id, direction, currency=None, *, see_private=True):
    with as_user(conn, user_id):
        return open_with_in(conn, user_id, person_id, direction, currency, see_private=see_private)


def open_with_in(conn, user_id, person_id, direction, currency=None, *, see_private=True):
    """Who can take a payment by person: one item takes it, several mean ask, none means offer to create."""
    if person_id is None:
        raise ValueError("a payment by person names the person")
    if direction not in DIRECTIONS:
        raise ValueError(f"the direction is one of: {', '.join(DIRECTIONS)}")
    if currency is not None:
        _check_currency(currency)
    require_user(conn, user_id)
    return [
        item_id
        for item_id, found_direction, found_currency, _, _ in _open_money(
            conn, user_id, person_id, see_private=see_private
        )
        if found_direction == direction and currency in (None, found_currency)
    ]


def _require_item(conn, user_id, item_id, see_private):
    """`NotFound` when there is no such item, or it is private and the read may not see it."""
    query = "SELECT 1 FROM item WHERE user_id = %s AND id = %s AND (%s OR NOT is_private)"
    if not conn.execute(query, [user_id, item_id, see_private]).fetchone():
        raise NotFound


def _open_money(conn, user_id, person_id=None, project_id=None, repeating=True, see_private=True):
    """(item, direction, currency, outstanding, missing) of the open money items, the oldest first."""
    where, params = ["b.user_id = %(user)s", "i.state = 'open'"], {"user": user_id}
    if person_id is not None:
        where.append(
            "EXISTS (SELECT FROM item_person AS p WHERE p.user_id = i.user_id AND p.item_id = i.id"
            " AND p.role = 'counterparty' AND p.person_id = %(person)s)"
        )
        params["person"] = person_id
    if project_id is not None:
        where.append("i.project_id = %(project)s")
        params["project"] = project_id
    if not see_private:
        where.append("NOT i.is_private")
    if not repeating:
        where.append(
            "NOT EXISTS (SELECT FROM follow_up AS f WHERE f.user_id = i.user_id AND f.item_id = i.id"
            " AND f.repeat_every IS NOT NULL)"
        )
    query = (
        "SELECT b.item_id, b.direction, b.currency, b.outstanding, b.missing"  # noqa: S608  the conditions are written here
        " FROM item_balance AS b JOIN item AS i ON i.user_id = b.user_id AND i.id = b.item_id"
        f" WHERE {' AND '.join(where)} ORDER BY i.created_at, i.id"
    )
    return conn.execute(query, params).fetchall()


def _record(conn, user_id, item_id, at, entry_type, amount, key, currency, occurred_on, occurrence_on=None):
    """Inside `changing`, with every value checked. `occurrence_on` is the date an `occurrence_payment` closes."""
    state = _state(conn, user_id, item_id)
    new_id = uuid.uuid4()
    with refusals(conn, user_id, item_id):
        query = "SELECT record_entry(%s, %s, %s, %s, %s::numeric, %s, %s, %s, %s, %s)"
        params = [item_id, new_id, uuid.uuid4(), entry_type, amount, currency, occurred_on, key, at, occurrence_on]
        entry_id = conn.execute(query, params).fetchone()[0]
    query = "SELECT id FROM completion WHERE user_id = %s AND item_id = %s AND request_key = %s"
    completion = conn.execute(query, [user_id, item_id, "ledger:" + key]).fetchone()
    reopened = state == "done" and _state(conn, user_id, item_id) == "open"
    return Recorded(entry_id, entry_id == new_id, completion[0] if completion else None, reopened)


def _reverse(conn, user_id, item_id, entry_id, at, key, occurred_on):
    """Inside `changing`."""
    state = _state(conn, user_id, item_id)
    payment = _live_payment(conn, user_id, entry_id)
    new_id = uuid.uuid4()
    with refusals(conn, user_id, item_id):
        query = "SELECT reverse_entry(%s, %s, %s, %s, %s)"
        reversal_id = conn.execute(query, [entry_id, new_id, key, occurred_on, at]).fetchone()[0]
    occurrence = occurrences.occurrence_of(conn, user_id, item_id) if payment else None
    if occurrence:
        states.move_after_undo(conn, user_id, item_id, occurrence, payment[0])
    reopened = state == "done" and _state(conn, user_id, item_id) == "open"
    return Recorded(reversal_id, reversal_id == new_id, None, reopened)


def _live_payment(conn, user_id, entry_id):
    """(id,) of the completion a payment made and that is not undone, which reversing it will undo. Otherwise None."""
    query = (
        "SELECT c.id FROM completion AS c JOIN ledger_entry AS e"
        " ON e.user_id = c.user_id AND e.item_id = c.item_id AND c.request_key = 'ledger:' || e.request_key"
        " WHERE e.user_id = %s AND e.id = %s AND e.entry_type = 'occurrence_payment' AND c.undone_at IS NULL"
    )
    return conn.execute(query, [user_id, entry_id]).fetchone()


def _principal_to_rewrite(conn, user_id, item_id, direction, currency):
    """(id, amount, day) of the principal a change of currency rewrites: the only live entry. Otherwise None."""
    query = "SELECT direction, currency FROM money WHERE user_id = %s AND item_id = %s"
    record = conn.execute(query, [user_id, item_id]).fetchone()
    if not record or record[1] == currency:
        return None
    query = (
        "SELECT e.id, e.amount, e.occurred_on, e.entry_type FROM ledger_entry AS e"
        " WHERE e.user_id = %s AND e.item_id = %s AND e.entry_type <> 'reversal' AND NOT EXISTS"
        " (SELECT FROM ledger_entry AS r WHERE r.user_id = e.user_id AND r.reverses_entry_id = e.id)"
    )
    live = conn.execute(query, [user_id, item_id]).fetchall()
    if len(live) != 1 or live[0][3] != "principal":
        return None
    # Reversing first would leave no live entry, and then the database would let both change.
    if record[0] != direction:
        raise ValueError("the direction and the currency do not change together")
    return live[0][:3]


def _entry_by_key(conn, user_id, key):
    """(id, item, type, reversed) of the user's entry with this request key, or None."""
    query = (
        "SELECT e.id, e.item_id, e.entry_type,"
        " EXISTS (SELECT FROM ledger_entry AS r WHERE r.user_id = e.user_id AND r.reverses_entry_id = e.id)"
        " FROM ledger_entry AS e WHERE e.user_id = %s AND e.request_key = %s"
    )
    return conn.execute(query, [user_id, key]).fetchone()


def _completion_by_key(conn, user_id, *keys):
    """(id, item) of the user's completion with one of these request keys, or None."""
    query = "SELECT id, item_id FROM completion WHERE user_id = %s AND request_key = ANY(%s)"
    return conn.execute(query, [user_id, list(keys)]).fetchone()


def _balance(conn, user_id, item_id):
    """(direction, currency, outstanding); an item without money has nothing outstanding."""
    query = "SELECT direction, currency, outstanding FROM item_balance WHERE user_id = %s AND item_id = %s"
    return conn.execute(query, [user_id, item_id]).fetchone() or (None, None, 0)


def _state(conn, user_id, item_id):
    return conn.execute("SELECT state FROM item WHERE user_id = %s AND id = %s", [user_id, item_id]).fetchone()[0]


def _today(conn, user_id, at):
    zone = conn.execute("SELECT timezone FROM app_user WHERE id = %s", [user_id]).fetchone()[0]
    return at.astimezone(ZoneInfo(zone)).date()


def _record_currency(conn, user_id, item_id):
    currency = _currency_of(conn, user_id, item_id)
    if not currency:
        raise ValueError("the item has no money")
    return currency


def _currency_of(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> str | None:
    query = "SELECT currency FROM money WHERE user_id = %s AND item_id = %s"
    row = conn.execute(query, [user_id, item_id]).fetchone()
    return row[0] if row else None


def _check_key(key):
    if not key:
        raise ValueError("the request key is empty")
    check_text(key, MAX_NAME)
    if key.startswith(_RESERVED):
        raise ValueError("the request key starts with a reserved prefix")


def _check_currency(currency):
    if not isinstance(currency, str) or not _is_currency(currency):
        raise ValueError("a currency is three capital letters")


def _check_amount(amount):
    # An exact type: a float is not exact, and bool is a subclass of int.
    if type(amount) not in (int, Decimal) or not Decimal(amount).is_finite():
        raise ValueError("an amount is an int or a Decimal")
    if not 0 < amount < _TOO_LARGE or Decimal(amount) % Decimal("0.01"):
        raise ValueError("an amount is above zero, below 10^14 and has at most two decimals")
