"""The rules of a change to an item that the bot and the API share. It words nothing."""

import uuid
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from functools import partial

import psycopg

from brain import (
    availability,
    calendar_store,
    follow_up,
    follow_up_store,
    items,
    ledger,
    line_facts,
    lists,
    occurrences,
    outbox_store,
    pacing,
    states,
    views,
)  # fmt: skip
from brain.clock import require_aware
from brain.errors import AlreadyDone, NeedsAmount, NeedsConfirmation, NotFound, NotOpen, PrivateRefused, Stale


def lock_for_change(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    *,
    other_id: uuid.UUID | None = None,
    waits: bool = False,
    adding: bool = False,
    schedule: bool = False,
    version: datetime | None = None,
    see_private: bool = True,
) -> None:
    """Take every lock of a change, held to the end of the caller's `as_user` transaction.

    `waits` also locks the items that wait for this one, `adding` is for a body that calls `take_in` and `schedule`
    for one that sets a trip choice: those two locks come before any item lock, or the bot can deadlock with us.
    Without `see_private`, a private `item_id` or `other_id` is `NotFound`, whatever `version` says.
    """
    if adding:
        lists.take_turns_adding(conn, user_id)
    if schedule:
        follow_up_store.schedule_lock(conn, user_id)
    waiting: list[uuid.UUID] = []
    if waits:
        follow_up_store.lock_waits(conn, user_id)
        waiting = follow_up_store.waiting_on(conn, user_id, item_id)
    states.lock_items(conn, user_id, {item_id, other_id, *waiting} - {None})
    for named in {item_id, other_id} - {None}:
        states.require_visible_in(conn, user_id, named, see_private)
    if version is not None:
        query = "SELECT updated_at FROM item WHERE user_id = %s AND id = %s"
        if conn.execute(query, [user_id, item_id]).fetchone()[0] != version:
            raise Stale


@contextmanager
def changing_item(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    *,
    other_id: uuid.UUID | None = None,
    waits: bool = False,
    adding: bool = False,
    schedule: bool = False,
    version: datetime | None = None,
    see_private: bool = True,
) -> Iterator[None]:
    """`lock_for_change`, then the body in a savepoint, then the sent messages of both items marked for editing."""
    require_aware(at)
    lock_for_change(
        conn,
        user_id,
        item_id,
        other_id=other_id,
        waits=waits,
        adding=adding,
        schedule=schedule,
        version=version,
        see_private=see_private,
    )
    with states.hiding_holder(conn, user_id, see_private), conn.transaction():
        yield
        # Last, as `outbox` rows are locked last.
        outbox_store.mark_stale(conn, user_id, {item_id, other_id} - {None}, at)


def check_private_change(see_private: bool, fields: Collection[str]) -> None:
    """`PrivateRefused` when the private mark is among the fields to change and private items are not seen."""
    if not see_private and "is_private" in fields:
        raise PrivateRefused


def repeating_role(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> str | None:
    occurrence = occurrences.occurrence_of(conn, user_id, item_id)
    return occurrence.role if occurrence else None


def offered_roles(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> tuple[str, ...]:
    """The roles a date can be given in: no other date ranks above the one that repeats."""
    repeating = repeating_role(conn, user_id, item_id)
    if repeating is None:
        return occurrences.ROLES
    return occurrences.ROLES[occurrences.ROLES.index(repeating) :]


def set_day_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, role: str, day: date
) -> None:
    """Put the date of `role` on `day`: a clock time keeps its hour and a range its length. ValueError for a day the
    repeat does not take.
    """
    dates = occurrences.dates_of(conn, user_id, item_id)
    # The date that drives the item is moved as «Otra fecha» moves it.
    if role == next((each for each in occurrences.ROLES if each in dates), None):
        follow_up.reschedule_in(conn, user_id, item_id, at, day)
        return
    if role not in dates:
        items.set_date_in(conn, user_id, item_id, at, role, items.Day(day, day))
        return
    zone = calendar_store.zone_of(conn, user_id)
    moved = occurrences.shifted(dates[role], day - pacing.day_of(dates[role], zone), zone)
    value = items.At(moved.at) if moved.at else items.Day(moved.first_day, moved.last_day)
    items.set_date_in(conn, user_id, item_id, at, role, value)


def remove_day_in(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, role: str) -> bool:
    """Take away the date of `role`. False, with nothing written, when the item has none."""
    if role not in occurrences.dates_of(conn, user_id, item_id):
        return False
    items.set_date_in(conn, user_id, item_id, at, role, None)
    return True


def link_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, other_id: uuid.UUID
) -> None:
    """Relate two items. An existing link writes nothing. ValueError for a new one to an item the bot's menu does not
    offer: a closed one or held money.
    """
    if _is_linked(conn, user_id, item_id, other_id):
        return
    if states.state_of(conn, user_id, other_id) != "open":
        raise ValueError("only an open item is linked")
    if ledger.has_money_in(conn, user_id, other_id) and ledger.balance_in(conn, user_id, other_id).direction == "held":
        raise ValueError("held money is not linked")
    items.link_in(conn, user_id, item_id, at, other_id)


def unlink_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, other_id: uuid.UUID
) -> bool:
    """False, with nothing written, when the items are not linked."""
    if not _is_linked(conn, user_id, item_id, other_id):
        return False
    items.unlink_in(conn, user_id, item_id, at, other_id)
    return True


def _is_linked(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, other_id: uuid.UUID) -> bool:
    return other_id in {other.id for other in views.linked_in(conn, user_id, item_id)}


def kind_of(field: str) -> str:
    """The kind of entry that `field` holds: a category, a project or a person."""
    return "person" if field.startswith("person_") else field


def held_entries(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, field: str) -> set[uuid.UUID]:
    """What the item has in `field` now."""
    item = views.item_in(conn, user_id, item_id)
    if kind_of(field) == "person":
        return {person_id for person_id, role in item.people if f"person_{role}" == field}
    entry_id = item.category_id if field == "category" else item.project_id
    return {entry_id} if entry_id else set()


def is_fixed(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, field: str) -> bool:
    """Whether what `field` holds is only replaced, never removed."""
    return field == "person_counterparty" and ledger.has_money_in(conn, user_id, item_id)


def give_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    field: str,
    entry_id: uuid.UUID,
    *,
    see_private: bool = True,
) -> None:
    """The item takes the entry: its category, its project, or a person in a role. NotFound if the entry is gone or
    archived, or without `see_private` used only by private items. The item is the caller's to check.
    """
    kind = kind_of(field)
    if entry_id not in {entry.id for entry in lists.entries_in(conn, user_id, kind, see_private=see_private)}:
        raise NotFound
    held = held_entries(conn, user_id, item_id, field)
    if entry_id in held:
        return
    if kind != "person":
        items.edit_in(conn, user_id, item_id, at, **{f"{kind}_id": entry_id})
        return
    role = field.removeprefix("person_")
    # A money item has one counterparty: the one before leaves only if the new one is taken.
    with conn.transaction():
        if is_fixed(conn, user_id, item_id, field):
            for other in held:
                items.remove_person_in(conn, user_id, item_id, at, other, role)
        items.add_person_in(conn, user_id, item_id, at, entry_id, role)


def take_away_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, field: str, entry_id: uuid.UUID
) -> bool:
    """The item loses the entry it has. False when it does not have it or it can only be replaced."""
    if entry_id not in held_entries(conn, user_id, item_id, field) or is_fixed(conn, user_id, item_id, field):
        return False
    if kind_of(field) != "person":
        items.edit_in(conn, user_id, item_id, at, **{f"{field}_id": None})
        return True
    role = field.removeprefix("person_")
    items.remove_person_in(conn, user_id, item_id, at, entry_id, role)
    # Turns are taken with the `with` person: with nobody left they end.
    turns = follow_up.rhythm_in(conn, user_id, item_id).turns
    if role == "with" and turns and not held_entries(conn, user_id, item_id, field):
        follow_up.set_turn_in(conn, user_id, item_id, at, None)
    return True


def set_turn_days_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, days: int | None
) -> None:
    turns = follow_up.rhythm_in(conn, user_id, item_id).turns
    # The same length again would start the turns over, and lose whose turn it is.
    if days != (turns[0] if turns else None):
        follow_up.set_turn_in(conn, user_id, item_id, at, days)


def set_pause_choice_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, needs_home: bool | None
) -> None:
    """The choice outside a trip review."""
    # A write with no trip would clear a confirmed pause.
    if calendar_store.item_rules_in(conn, user_id, item_id).needs_home is not needs_home:
        availability.set_needs_home_in(conn, user_id, at, item_id, needs_home)


def set_trip_choice_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    needs_home: bool | None,
    trip_id: uuid.UUID,
    confirm_day: date | None,
) -> None:
    """The choice in a trip's review. Pausing a dated item asks first: `NeedsConfirmation` unless `confirm_day` is the
    due's last day. The caller holds the schedule lock and then the item's, so that the due cannot change.
    """
    choose = partial(availability.set_needs_home_in, conn, user_id, at, item_id, needs_home, trip_id)
    try:
        choose()
    except NeedsConfirmation as asked:
        if confirm_day != asked.due[1]:
            raise
        choose(confirm=True)


def undo_snooze_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, revision: int
) -> bool:
    """False, with nothing written, if a later snooze or undo came first."""
    query = "SELECT snooze_count FROM follow_up WHERE user_id = %s AND item_id = %s"
    row = conn.execute(query, [user_id, item_id]).fetchone()
    # The pause before is not kept: undoing a second snooze leaves the item not snoozed.
    before = follow_up.Snoozed(None, max((row[0] if row else 0) - 1, 0), revision, False)
    return bool(follow_up.undo_snooze_in(conn, user_id, item_id, at, before))


def check_done_count(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, count: int) -> None:
    """A repeating item is not done twice from one old view."""
    if line_facts.done_count(conn, user_id, item_id) != count:
        raise AlreadyDone


def require_no_amount(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> None:
    if line_facts.is_bill(conn, user_id, item_id):
        record = ledger.balance_in(conn, user_id, item_id)
        raise NeedsAmount(record.usual_amount, record.currency)


def pay_bill_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    amount: Decimal,
    request_key: str,
    currency: str | None = None,
    paid_on: date | None = None,
) -> ledger.Recorded:
    """This time's payment of a repeating bill. The caller holds the item's lock."""
    if states.state_of(conn, user_id, item_id) == "dropped":
        raise NotOpen("dropped")
    if not line_facts.is_bill(conn, user_id, item_id):
        raise ValueError("the item is not a bill")
    return ledger.record_in(conn, user_id, item_id, at, "occurrence_payment", amount, request_key, currency, paid_on)
