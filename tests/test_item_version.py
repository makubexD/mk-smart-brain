"""Every change to an item moves `item.updated_at`, the version a caller reads it with (spec-api.md section 2)."""

import threading
from decimal import Decimal

import pytest

from brain import availability, follow_up, items, ledger, lists, states
from brain.db.session import as_user
from conftest import connect
from test_messages import (  # noqa: F401  `admin` and the like are fixtures
    FRIDAY,
    LATER,
    NOW,
    admin,
    conn,
    create,
    queue,
    repeating,
    user,
)  # fmt: skip


def version(admin, item_id):
    return admin.execute("SELECT updated_at FROM item WHERE id = %s", [item_id]).fetchone()[0]


def entry_id_of(conn, user, item_id):
    with as_user(conn, user):
        return ledger.history_in(conn, user, item_id)[-1].id


def owing(conn, user, direction="owe"):
    item_id = create(conn, user)
    ledger.set_money(conn, user, item_id, NOW, direction, "PEN")
    return item_id


def lent(conn, user):
    item_id = owing(conn, user)
    ledger.record(conn, user, item_id, NOW, "principal", Decimal(50), f"loan:{item_id}")
    return item_id


def bill(conn, user):
    item_id = repeating(conn, user)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    return item_id


def person(conn, user):
    return lists.add(conn, user, "person", "Ana")


def with_person(conn, user, item_id):
    ana = person(conn, user)
    items.add_person(conn, user, item_id, NOW, ana, "with")
    return ana


def edit(field, value):
    """An item and the change of one field of it."""

    def build(conn, user):
        item_id = create(conn, user)
        return [item_id], lambda: items.edit(conn, user, item_id, LATER, **{field: value})

    return build


def edit_entry(kind):
    def build(conn, user):
        item_id = create(conn, user)
        entry_id = lists.add(conn, user, kind, "Casa")
        return [item_id], lambda: items.edit(conn, user, item_id, LATER, **{f"{kind}_id": entry_id})

    return build


def simple(change, setup=create):
    def build(conn, user):
        item_id = setup(conn, user)
        return [item_id], lambda: change(conn, user, item_id)

    return build


def date_set(conn, user):
    item_id = create(conn, user)
    day = items.Day(FRIDAY, FRIDAY)
    return [item_id], lambda: items.set_date(conn, user, item_id, LATER, "due", day)


def date_removed(conn, user):
    item_id = items.create(
        conn, user, NOW, "Foco", dates={"on": items.Day(FRIDAY, FRIDAY), "due": items.Day(FRIDAY, FRIDAY)}
    ).item_id
    return [item_id], lambda: items.set_date(conn, user, item_id, LATER, "due", None)


def person_added(conn, user):
    item_id, ana = create(conn, user), person(conn, user)
    return [item_id], lambda: items.add_person(conn, user, item_id, LATER, ana, "with")


def person_removed(conn, user):
    item_id = create(conn, user)
    ana = with_person(conn, user, item_id)
    return [item_id], lambda: items.remove_person(conn, user, item_id, LATER, ana, "with")


def linked(conn, user):
    first, second = create(conn, user), create(conn, user, "Otro")
    return [first, second], lambda: items.link(conn, user, first, LATER, second)


def unlinked(conn, user):
    first, second = create(conn, user), create(conn, user, "Otro")
    items.link(conn, user, first, NOW, second)
    return [first, second], lambda: items.unlink(conn, user, first, LATER, second)


def money_removed(conn, user):
    item_id = owing(conn, user)
    return [item_id], lambda: ledger.remove_money(conn, user, item_id, LATER)


def currency(conn, user):
    item_id = owing(conn, user)
    return [item_id], lambda: ledger.set_money(conn, user, item_id, LATER, "owe", "USD")


def reversal(conn, user):
    item_id = lent(conn, user)
    entry_id = entry_id_of(conn, user, item_id)
    return [item_id], lambda: ledger.reverse(conn, user, entry_id, LATER, "rev")


def turns(conn, user):
    item_id = repeating(conn, user)
    with_person(conn, user, item_id)
    return [item_id], lambda: follow_up.set_turn(conn, user, item_id, LATER, 7)


def swapped(conn, user):
    item_id = repeating(conn, user)
    with_person(conn, user, item_id)
    follow_up.set_turn(conn, user, item_id, NOW, 7)
    with as_user(conn, user):
        anchor = follow_up.rhythm_in(conn, user, item_id).turns[1]
    return [item_id], lambda: follow_up.swap_turn(conn, user, item_id, LATER, anchor)


def wait_set(conn, user):
    awaited, waiter = create(conn, user), create(conn, user, "Otro")
    return [waiter], lambda: follow_up.set_wait(conn, user, waiter, LATER, awaited)


def waiting(conn, user):
    awaited, waiter = create(conn, user), create(conn, user, "Otro")
    follow_up.set_wait(conn, user, waiter, NOW, awaited)
    return awaited, waiter


def wait_removed(conn, user):
    _, waiter = waiting(conn, user)
    return [waiter], lambda: follow_up.set_wait(conn, user, waiter, LATER, None)


def released_by_a_drop(conn, user):
    awaited, waiter = waiting(conn, user)
    return [awaited, waiter], lambda: states.drop(conn, user, awaited, LATER)


def released_by_a_money_drop(conn, user):
    awaited, waiter = waiting(conn, user)
    ledger.set_money(conn, user, awaited, NOW, "owe", "PEN")
    ledger.record(conn, user, awaited, NOW, "principal", Decimal(50), f"loan:{awaited}")
    return [awaited, waiter], lambda: ledger.drop(conn, user, awaited, "drop", LATER, balance="keep")


def snooze_undone(conn, user):
    item_id = create(conn, user)
    snoozed = follow_up.snooze(conn, user, item_id, NOW, "tomorrow", 0)
    return [item_id], lambda: follow_up.undo_snooze(conn, user, item_id, LATER, snoozed)


def undone_drop(conn, user):
    item_id = create(conn, user)
    states.drop(conn, user, item_id, NOW)
    return [item_id], lambda: ledger.undo_drop(conn, user, item_id, LATER)


def undone_done(setup, done):
    def build(conn, user):
        item_id = setup(conn, user)
        completion_id = done(conn, user, item_id)
        return [item_id], lambda: ledger.undo_done(conn, user, item_id, completion_id, LATER)

    return build


def plain_done(conn, user, item_id):
    return ledger.done(conn, user, item_id, "done", NOW).completion_id


def payment_done(conn, user, item_id):
    recorded = ledger.record(conn, user, item_id, NOW, "occurrence_payment", Decimal(80), "pay")
    return recorded.completion_id


def rest_done(conn, user, item_id):
    return ledger.done(conn, user, item_id, "done", NOW, rest="paid").completion_id


def category_removed(conn, user):
    item_id = create(conn, user)
    category_id = lists.add(conn, user, "category", "Casa")
    items.edit(conn, user, item_id, NOW, category_id=category_id)

    def remove():
        with as_user(conn, user):
            lists.remove_category_in(conn, user, category_id, LATER)

    return [item_id], remove


CHANGES = {
    "title": edit("title", "Otro"),
    "note": edit("note", "nota"),
    "urgent": edit("urgent", True),
    "private": edit("is_private", True),
    "proof": edit("proof", "required"),
    "also called": edit("also_called", ["foquito"]),
    "category": edit_entry("category"),
    "project": edit_entry("project"),
    "date set": date_set,
    "date removed": date_removed,
    "person added": person_added,
    "person removed": person_removed,
    "linked": linked,
    "unlinked": unlinked,
    "money record": simple(lambda c, u, i: ledger.set_money(c, u, i, LATER, "owe", "PEN")),
    "money removed": money_removed,
    "currency": currency,
    "usual amount": simple(lambda c, u, i: ledger.set_usual_amount(c, u, i, LATER, Decimal(80)), bill),
    "entry": simple(lambda c, u, i: ledger.record(c, u, i, LATER, "principal", Decimal(5), "loan"), owing),
    "reversal": reversal,
    "repeat": simple(lambda c, u, i: follow_up.set_repeat(c, u, i, LATER, 1, "week")),
    "turns": turns,
    "swap": swapped,
    "wait set": wait_set,
    "wait removed": wait_removed,
    "released by a drop": released_by_a_drop,
    "released by a drop with a balance": released_by_a_money_drop,
    "pace": simple(lambda c, u, i: follow_up.set_pace(c, u, i, LATER, 2, "day")),
    "on ignore": simple(lambda c, u, i: follow_up.set_on_ignore(c, u, i, LATER, "never")),
    "moment": simple(lambda c, u, i: availability.set_moment(c, u, LATER, i, "work")),
    "needs home": simple(lambda c, u, i: availability.set_needs_home(c, u, LATER, i, True)),
    "snooze": simple(lambda c, u, i: follow_up.snooze(c, u, i, LATER, "tomorrow", 0)),
    "snooze undone": snooze_undone,
    "keep": simple(lambda c, u, i: follow_up.keep(c, u, i, LATER)),
    "reschedule": simple(lambda c, u, i: follow_up.reschedule(c, u, i, LATER, FRIDAY)),
    "skip once": simple(lambda c, u, i: follow_up.skip_once(c, u, i, LATER, FRIDAY), repeating),
    "done": simple(lambda c, u, i: ledger.done(c, u, i, "done", LATER)),
    "done repeating": simple(lambda c, u, i: ledger.done(c, u, i, "done", LATER), repeating),
    "drop": simple(lambda c, u, i: states.drop(c, u, i, LATER)),
    "drop undone": undone_drop,
    "done undone": undone_done(create, plain_done),
    "repeating done undone": undone_done(repeating, plain_done),
    "bill payment undone": undone_done(bill, payment_done),
    "done with the rest undone": undone_done(lent, rest_done),
    "category removed": category_removed,
}


@pytest.mark.parametrize("build", CHANGES.values(), ids=CHANGES.keys())
def test_a_change_moves_the_version(conn, admin, user, build):
    item_ids, change = build(conn, user)

    change()

    assert [version(admin, item_id) for item_id in item_ids] == [LATER] * len(item_ids)


def recomputed(conn, user):
    item_id = create(conn, user)
    return [item_id], lambda: follow_up.recompute(conn, user, LATER, [item_id])


def trip_added(conn, user):
    item_id = create(conn, user)
    return [item_id], lambda: availability.add_trip(conn, user, LATER, FRIDAY, FRIDAY)


def week_changed(conn, user):
    item_id = create(conn, user)
    return [item_id], lambda: availability.add_day(conn, user, LATER, "off", FRIDAY)


def repeated_entry(conn, user):
    item_id = owing(conn, user)
    ledger.record(conn, user, item_id, NOW, "principal", Decimal(5), "loan")
    return [item_id], lambda: ledger.record(conn, user, item_id, LATER, "principal", Decimal(5), "loan")


def repeated_done(conn, user):
    item_id = repeating(conn, user)
    ledger.done(conn, user, item_id, "done", NOW)
    return [item_id], lambda: ledger.done(conn, user, item_id, "done", LATER)


STILL = {
    "a recompute": recomputed,
    "a trip": trip_added,
    "a day off": week_changed,
    "a repeated entry": repeated_entry,
    "a repeated done": repeated_done,
}


@pytest.mark.parametrize("build", STILL.values(), ids=STILL.keys())
def test_what_is_no_change_leaves_the_version(conn, admin, user, build):
    item_ids, run = build(conn, user)
    before = [version(admin, item_id) for item_id in item_ids]

    run()

    assert [version(admin, item_id) for item_id in item_ids] == before


def test_a_send_leaves_the_version(conn, admin, user, queue):
    item_id = create(conn, user)
    row = queue.row(item_id)
    before = version(admin, item_id)

    queue.send(row)

    assert version(admin, item_id) == before


def test_a_drop_takes_the_waiters_before_any_follow_up_row(conn, database, user):
    """An edit of a waiter holds its item, then asks for its `follow_up` row: the drop must queue on the item."""
    awaited, waiter = waiting(conn, user)
    with connect(database, "app") as other, as_user(other, user):
        states.lock_item(other, user, waiter)
        conn.execute("SET lock_timeout = '1s'")
        with pytest.raises(Exception, match="lock timeout"):
            states.drop(conn, user, awaited, LATER)
        other.execute("SELECT 1 FROM follow_up WHERE item_id = %s FOR UPDATE NOWAIT", [waiter])


def test_removing_a_category_moves_an_item_filed_under_it_meanwhile(conn, admin, database, user):
    item_id = create(conn, user)
    category_id = lists.add(conn, user, "category", "Casa")
    with connect(database, "app") as other:
        with as_user(other, user):
            items.edit_in(other, user, item_id, NOW, category_id=category_id)
            thread = threading.Thread(target=lambda: lists.remove_category(conn, user, category_id, LATER))
            thread.start()
            thread.join(0.5)
            assert thread.is_alive()  # it waits for the edit
        thread.join(10)

    assert version(admin, item_id) == LATER
