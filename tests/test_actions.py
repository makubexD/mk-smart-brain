"""The refusals, the locks and the version of a change to an item (spec-api.md section 2)."""

import uuid
from datetime import timedelta
from decimal import Decimal

import psycopg
import pytest

from brain import actions, availability, follow_up, follow_up_store, items, ledger, lists, occurrences, states
from brain.db.session import as_user
from brain.errors import AlreadyDone, HeldOpen, NeedsAmount, NotFound, NotOpen, Stale
from seed import seed
from test_messages import (  # noqa: F401  `admin` and the like are fixtures
    FRIDAY,
    LIMA,
    NOW,
    admin,
    at,
    conn,
    create,
    queue,
    repeating,
    user,
)  # fmt: skip


def title_of(admin, item_id):
    return admin.execute("SELECT title FROM item WHERE id = %s", [item_id]).fetchone()[0]


def version_of(admin, item_id):
    return admin.execute("SELECT updated_at FROM item WHERE id = %s", [item_id]).fetchone()[0]


def marked(admin, item_id):
    query = "SELECT count(*) FROM outbox WHERE item_id = %s AND stale_at IS NOT NULL"
    return admin.execute(query, [item_id]).fetchone()[0]


@pytest.fixture
def sent_item(conn, user, queue):
    item_id = create(conn, user)
    queue.send(queue.row(item_id))
    return item_id


def close(conn, user, item_id, how):
    if how == "done":
        states.done(conn, user, item_id, "key", NOW)
    else:
        states.drop(conn, user, item_id, NOW)


def test_an_open_item_passes(conn, user):
    item_id = create(conn, user)

    with as_user(conn, user):
        states.require_open(conn, user, item_id)


@pytest.mark.parametrize("how", ["done", "dropped"])
def test_a_closed_item_is_not_open(conn, user, how):
    item_id = create(conn, user)
    close(conn, user, item_id, how)

    with as_user(conn, user), pytest.raises(NotOpen) as refused:
        states.require_open(conn, user, item_id)

    assert refused.value.state == how


def test_another_users_item_is_not_found(admin, conn, user):
    other = uuid.uuid4()
    seed(admin, other)
    item_id = admin.execute("SELECT id FROM item WHERE user_id = %s LIMIT 1", [other]).fetchone()[0]

    with as_user(conn, user):
        with pytest.raises(NotFound):
            states.state_of(conn, user, item_id)
        with pytest.raises(NotFound):
            actions.lock_for_change(conn, user, item_id)


def test_the_current_version_passes(conn, admin, user, sent_item):
    version = version_of(admin, sent_item)

    with as_user(conn, user), actions.changing_item(conn, user, NOW, sent_item, version=version):
        items.edit_in(conn, user, sent_item, NOW, title="Otro")

    assert title_of(admin, sent_item) == "Otro"
    assert marked(admin, sent_item) == 1


def test_an_older_version_is_stale_and_writes_nothing(conn, admin, user, sent_item):
    version = version_of(admin, sent_item) - timedelta(seconds=1)

    with (
        pytest.raises(Stale),
        as_user(conn, user),
        actions.changing_item(conn, user, NOW, sent_item, version=version),
    ):
        pytest.fail("the body ran")

    assert title_of(admin, sent_item) == "Foco"
    assert marked(admin, sent_item) == 0


def test_an_error_in_the_body_writes_nothing(conn, admin, user, sent_item):
    with as_user(conn, user), pytest.raises(RuntimeError), actions.changing_item(conn, user, NOW, sent_item):
        items.edit_in(conn, user, sent_item, NOW, title="Otro")
        raise RuntimeError

    assert title_of(admin, sent_item) == "Foco"
    assert marked(admin, sent_item) == 0


def test_the_items_that_wait_are_locked_too(conn, admin, user):
    awaited = create(conn, user)
    waiting = create(conn, user, "Otro")
    follow_up.set_wait(conn, user, waiting, NOW, awaited)
    query = "SELECT 1 FROM item WHERE id = %s FOR UPDATE NOWAIT"

    with as_user(conn, user):
        actions.lock_for_change(conn, user, awaited, waits=True)

        with pytest.raises(psycopg.errors.LockNotAvailable):
            admin.execute(query, [waiting])


def date_of(admin, item_id, role):
    query = "SELECT first_day, last_day, at FROM item_date WHERE item_id = %s AND role = %s"
    return admin.execute(query, [item_id, role]).fetchone()


def move(conn, user, item_id, role, day):
    with as_user(conn, user):
        actions.set_day_in(conn, user, item_id, NOW, role, day)


def test_a_clock_time_keeps_its_hour(conn, admin, user):
    moment = at(9, 30)
    item_id = items.create(conn, user, NOW, "Foco", dates={"on": items.At(moment)}).item_id

    move(conn, user, item_id, "on", moment.astimezone(LIMA).date() + timedelta(days=3))

    assert date_of(admin, item_id, "on")[2] == moment + timedelta(days=3)


def test_a_range_keeps_its_length(conn, admin, user):
    days = items.Day(FRIDAY, FRIDAY + timedelta(days=2))
    item_id = items.create(conn, user, NOW, "Foco", dates={"on": items.Day(FRIDAY, FRIDAY), "due": days}).item_id

    move(conn, user, item_id, "due", FRIDAY + timedelta(days=7))

    first, last, _ = date_of(admin, item_id, "due")
    assert (first, last) == (FRIDAY + timedelta(days=7), FRIDAY + timedelta(days=9))


def test_the_date_that_drives_the_item_reschedules_it(conn, admin, user):
    item_id = create(conn, user)
    before = admin.execute("SELECT next_fire_at FROM follow_up WHERE item_id = %s", [item_id]).fetchone()[0]

    move(conn, user, item_id, "on", FRIDAY + timedelta(days=7))

    assert date_of(admin, item_id, "on")[0] == FRIDAY + timedelta(days=7)
    assert admin.execute("SELECT next_fire_at FROM follow_up WHERE item_id = %s", [item_id]).fetchone()[0] > before


def test_no_role_above_the_repeating_one_is_offered(conn, user):
    item_id = create(conn, user)

    with as_user(conn, user):
        assert actions.offered_roles(conn, user, item_id) == occurrences.ROLES

    follow_up.set_repeat(conn, user, item_id, NOW, 1, "week")

    with as_user(conn, user):
        assert actions.offered_roles(conn, user, item_id) == occurrences.ROLES[occurrences.ROLES.index("on") :]


def person(conn, user, name):
    return lists.add(conn, user, "person", name)


def people_of(admin, item_id):
    query = "SELECT person_id, role FROM item_person WHERE item_id = %s"
    return set(admin.execute(query, [item_id]).fetchall())


def give(conn, user, item_id, field, entry_id):
    with as_user(conn, user):
        actions.give_in(conn, user, item_id, NOW, field, entry_id)


def take(conn, user, item_id, field, entry_id):
    with as_user(conn, user):
        return actions.take_away_in(conn, user, item_id, NOW, field, entry_id)


def test_a_money_items_counterparty_is_replaced_and_not_removed(conn, admin, user):
    ana, bea = person(conn, user, "Ana"), person(conn, user, "Bea")
    item_id = create(conn, user)
    items.add_person(conn, user, item_id, NOW, ana, "counterparty")
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")

    give(conn, user, item_id, "person_counterparty", bea)

    assert people_of(admin, item_id) == {(bea, "counterparty")}
    assert take(conn, user, item_id, "person_counterparty", bea) is False
    assert people_of(admin, item_id) == {(bea, "counterparty")}


def test_a_refused_replacement_keeps_the_old_one(conn, admin, user):
    ana, bea = person(conn, user, "Ana"), person(conn, user, "Bea")
    first, second = create(conn, user), create(conn, user, "Otro")
    for item_id, holder in ((first, ana), (second, bea)):
        items.add_person(conn, user, item_id, NOW, holder, "counterparty")
        ledger.set_money(conn, user, item_id, NOW, "held", "PEN")

    with pytest.raises(HeldOpen):
        give(conn, user, second, "person_counterparty", ana)

    assert people_of(admin, second) == {(bea, "counterparty")}


def test_removing_the_last_with_person_ends_the_turns(conn, user):
    ana = person(conn, user, "Ana")
    item_id = repeating(conn, user)
    give(conn, user, item_id, "person_with", ana)
    follow_up.set_turn(conn, user, item_id, NOW, 7)

    assert take(conn, user, item_id, "person_with", ana) is True

    with as_user(conn, user):
        assert not follow_up.rhythm_in(conn, user, item_id).turns


def test_an_entry_the_item_lacks_is_not_removed(conn, user):
    ana = person(conn, user, "Ana")
    item_id = create(conn, user)

    assert take(conn, user, item_id, "person_with", ana) is False


def test_an_archived_entry_is_not_found(conn, user):
    ana = person(conn, user, "Ana")
    item_id = create(conn, user)
    lists.archive(conn, user, "person", ana, NOW)

    with pytest.raises(NotFound):
        give(conn, user, item_id, "person_with", ana)


def set_turn_days(conn, user, item_id, when, days):
    with as_user(conn, user):
        actions.set_turn_days_in(conn, user, item_id, when, days)


def test_the_same_turn_length_keeps_whose_turn_it_is(conn, admin, user):
    item_id = repeating(conn, user)
    give(conn, user, item_id, "person_with", person(conn, user, "Ana"))
    set_turn_days(conn, user, item_id, NOW, 7)
    query = "SELECT turn_anchor FROM follow_up WHERE item_id = %s"
    before = admin.execute(query, [item_id]).fetchone()[0]

    set_turn_days(conn, user, item_id, NOW + timedelta(days=3), 7)

    assert admin.execute(query, [item_id]).fetchone()[0] == before

    set_turn_days(conn, user, item_id, NOW + timedelta(days=3), 14)

    assert admin.execute(query, [item_id]).fetchone()[0] == before + timedelta(days=3)


def test_the_same_trip_choice_keeps_the_confirmed_pause(conn, admin, user):
    item_id = items.create(conn, user, NOW, "Foco", dates={"due": items.Day(FRIDAY, FRIDAY)}).item_id
    trip_id = availability.add_trip(conn, user, NOW, FRIDAY, FRIDAY).id
    availability.set_needs_home(conn, user, NOW, item_id, True, trip_id, confirm=True)

    with as_user(conn, user):
        actions.set_pause_choice_in(conn, user, item_id, NOW, True)

    query = "SELECT confirmed_trip_id FROM item_availability WHERE item_id = %s"
    assert admin.execute(query, [item_id]).fetchone()[0] == trip_id


def test_an_undo_of_a_snooze(conn, admin, user):
    item_id = create(conn, user)
    query = "SELECT paused_until, snooze_count, snooze_revision FROM follow_up WHERE item_id = %s"
    snoozed = follow_up.snooze(conn, user, item_id, NOW, "tomorrow", 0)
    after_snooze = admin.execute(query, [item_id]).fetchone()

    with as_user(conn, user):
        assert actions.undo_snooze_in(conn, user, item_id, NOW, snoozed.revision - 1) is False
    assert admin.execute(query, [item_id]).fetchone() == after_snooze

    with as_user(conn, user):
        assert actions.undo_snooze_in(conn, user, item_id, NOW, snoozed.revision) is True
    assert admin.execute(query, [item_id]).fetchone() == (None, 0, snoozed.revision + 1)


def bill(conn, user):
    item_id = create(conn, user, "Luz")
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "month")
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    return item_id


def completions(admin, item_id):
    return admin.execute("SELECT count(*) FROM completion WHERE item_id = %s", [item_id]).fetchone()[0]


def test_an_old_count_raises_and_writes_nothing(conn, admin, user):
    item_id = repeating(conn, user)
    states.done(conn, user, item_id, "tg:done:1", NOW)

    with as_user(conn, user), pytest.raises(AlreadyDone):
        actions.check_done_count(conn, user, item_id, 0)

    assert completions(admin, item_id) == 1


def test_the_current_count_passes(conn, user):
    item_id = repeating(conn, user)

    with as_user(conn, user):
        actions.check_done_count(conn, user, item_id, 0)


def test_an_item_that_is_no_bill_needs_no_amount(conn, user):
    item_id = repeating(conn, user)

    with as_user(conn, user):
        actions.require_no_amount(conn, user, item_id)


@pytest.mark.parametrize("usual", [None, Decimal(80)])
def test_a_bill_needs_an_amount(conn, user, usual):
    item_id = bill(conn, user)
    if usual is not None:
        ledger.set_usual_amount(conn, user, item_id, NOW, usual)

    with as_user(conn, user), pytest.raises(NeedsAmount) as needed:
        actions.require_no_amount(conn, user, item_id)

    assert (needed.value.usual, needed.value.currency) == (usual, "PEN")


def pay(conn, user, item_id, key="pay"):
    with as_user(conn, user):
        return actions.pay_bill_in(conn, user, item_id, NOW, Decimal(80), key)


def test_a_payment_of_a_date_closes_it(conn, admin, user):
    item_id = bill(conn, user)

    paid = pay(conn, user, item_id)

    assert (paid.new, paid.completion_id is not None) == (True, True)
    assert completions(admin, item_id) == 1


def test_the_same_key_twice_records_once(conn, admin, user):
    item_id = bill(conn, user)

    pay(conn, user, item_id)

    assert pay(conn, user, item_id).new is False
    assert completions(admin, item_id) == 1


def test_a_payment_is_refused_when_dropped_or_not_a_bill(conn, user):
    dropped, plain = bill(conn, user), repeating(conn, user)
    states.drop(conn, user, dropped, NOW)

    with pytest.raises(NotOpen):
        pay(conn, user, dropped)
    with pytest.raises(ValueError, match="not a bill"):
        pay(conn, user, plain, "other")


@pytest.mark.parametrize(
    ("option", "module", "taken"),
    [("adding", lists, "take_turns_adding"), ("schedule", follow_up_store, "schedule_lock")],
)
def test_the_locks_that_come_before_any_item_lock(conn, user, monkeypatch, option, module, taken):
    item_id = create(conn, user)
    order = []
    for owner, name in ((module, taken), (states, "lock_items")):
        real = getattr(owner, name)

        def noted(*args, name=name, real=real):
            order.append(name)
            return real(*args)

        monkeypatch.setattr(owner, name, noted)

    with as_user(conn, user), actions.changing_item(conn, user, NOW, item_id, **{option: True}):
        pass

    assert order == [taken, "lock_items"]


@pytest.mark.parametrize("role, removed", [("due", True), ("start", False)])
def test_only_a_date_the_item_has_is_removed(conn, admin, user, role, removed):
    dated = {"due": items.Day(NOW.date(), NOW.date())}
    item_id = items.create(conn, user, NOW, "Foco", dates=dated).item_id

    with as_user(conn, user):
        assert actions.remove_day_in(conn, user, item_id, NOW, role) is removed

    assert (date_of(admin, item_id, "due") is None) is removed


def test_a_link_and_its_removal_are_told_apart_from_nothing(conn, user):
    first, second = (items.create(conn, user, NOW, title).item_id for title in ("Uno", "Dos"))

    with as_user(conn, user):
        missing = actions.unlink_in(conn, user, first, NOW, second)
        actions.link_in(conn, user, first, NOW, second)
        actions.link_in(conn, user, first, NOW, second)
        removed = actions.unlink_in(conn, user, second, NOW, first)

    assert (missing, removed) == (False, True)
