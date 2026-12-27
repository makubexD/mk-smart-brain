"""What an operation raises besides ValueError, for a value that cannot be accepted.

It imports no module of operations, so that all of them can use it.
"""

import uuid
from contextlib import contextmanager

import psycopg


class NotFound(Exception):
    """It does not exist, or it is not the user's: the two are not told apart."""


class NotOpen(ValueError):
    """The item is closed, so the change is refused. `state` is what it is now."""

    def __init__(self, state):
        super().__init__("the item is not open")
        self.state = state


class Stale(ValueError):
    """The item changed since the version the caller read."""

    def __init__(self):
        super().__init__("the item has changed")


class AlreadyDone(ValueError):
    """The item was done since the view that was acted on was drawn."""

    def __init__(self):
        super().__init__("the item was already done")


class NeedsAmount(ValueError):
    """A bill is closed by a payment, so its amount is asked. `usual` and `currency` may be None."""

    def __init__(self, usual, currency):
        super().__init__("the payment needs an amount")
        self.usual, self.currency = usual, currency


class AlreadyReversed(ValueError):
    """The entry was reversed before."""

    def __init__(self):
        super().__init__("the entry is already reversed")


class NotReversible(ValueError):
    """The record's entries cannot be reversed now."""

    def __init__(self):
        super().__init__("the entry cannot be reversed now")


class ArchivedName(ValueError):
    """The name is held by an archived entry, which can be restored."""

    def __init__(self, entry_id):
        super().__init__("the name belongs to an archived entry")
        self.entry_id = entry_id


class AboveBalance(ValueError):
    """The entry would take the balance below zero. `left` is what there is."""

    def __init__(self, left, currency):
        super().__init__("the amount is above the balance")
        self.left, self.currency = left, currency


class HasBalance(ValueError):
    """The item still has a balance, so the caller says what happens to the money."""

    def __init__(self, left, currency):
        super().__init__("the item has a balance")
        self.left, self.currency = left, currency


class BalanceChanged(HasBalance):
    """An entry was written or reversed since the balance was shown. `left` is what there is now."""


class SeveralPeople(ValueError):
    """A name is more than one person's. `people` are their ids, for the tap to pick from."""

    def __init__(self, people):
        super().__init__("several people have this name")
        self.people = people


class PrivateRefused(ValueError):
    """Without seeing private items, none is made and no mark is put on or taken off."""

    def __init__(self):
        super().__init__("private items cannot be made or changed")


class HeldOpen(ValueError):
    """Another `held` item is open for the person and currency."""

    def __init__(self, item_id):
        super().__init__("another held item is open for this person and currency")
        self.item_id = item_id


class NeedsConfirmation(ValueError):
    """Pausing an item with a `due` takes a confirmed tap. `due` is its `(first_day, last_day)`."""

    def __init__(self, due):
        super().__init__("pausing an item with a due day must be confirmed")
        self.due = due


class Refused(ValueError):
    """A refusal that is only its reason. `reason` is the word the API answers."""

    def __init__(self, reason):
        super().__init__("the request is refused")
        self.reason = reason


# The codes of the ledger functions that mean the request cannot be accepted.
_REFUSED = {
    "LG003": "the entry that closed the item is live",
    "LG006": "the entry cannot be reversed",
    "LG007": "the currency differs from the record's",
    "LG009": "the type is not allowed for this item",
    "LG010": "the item is dropped",
    "LG011": "the item has entries",
    "LG012": "a money item has one counterparty",
    "LG013": "not a valid amount",
    "LG014": "a repeating item cannot take this money",
    "LG015": "the item has no money",
    "LG016": "only a repeating item has a usual amount",
    "23505": "the request key was used for something else",
}


@contextmanager
def refusals(conn, user_id, item_id):
    """A savepoint of its own, in which a refusal of the database is raised as ours.

    The caller holds the item's lock from outside it, so the balance read after the rollback is current.
    """
    try:
        with conn.transaction():
            yield
    except psycopg.Error as error:
        if error.sqlstate in ("LG001", "LG002"):
            query = "SELECT outstanding, currency FROM item_balance WHERE user_id = %s AND item_id = %s"
            left, currency = conn.execute(query, [user_id, item_id]).fetchone()
            kind = AboveBalance if error.sqlstate == "LG001" else HasBalance
            raise kind(left, currency) from None
        if error.sqlstate == "LG004":
            raise HeldOpen(uuid.UUID(error.diag.message_detail)) from None
        if error.sqlstate in _REFUSED:
            raise ValueError(_REFUSED[error.sqlstate]) from None
        raise
