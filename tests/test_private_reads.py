"""Reads that leave private items out (spec-api.md section 5)."""

from datetime import timedelta
from decimal import Decimal

import pytest

import private_data
from brain import availability, follow_up, items, ledger, lists, views
from brain.db.session import as_user
from brain.errors import NotFound, SeveralPeople
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures


@pytest.fixture
def data(conn, user):
    return private_data.make(conn, user, NOW)


def ids(found):
    return {item.id for item in found}


@pytest.mark.parametrize("filtered_by", [None, "person", "project", "category"])
def test_a_list_and_its_count_leave_the_private_item_out(conn, user, data, filtered_by):
    def filters(side):
        return {f"{filtered_by}_id": getattr(side, filtered_by)} if filtered_by else {}

    for side in (data.shown, data.hidden):
        mine = filters(side)
        everything = ids(views.listing(conn, user, NOW, **mine))
        public = ids(views.listing(conn, user, NOW, see_private=False, **mine))

        assert side.item in everything
        assert public == everything - {data.hidden.item}
        assert views.count(conn, user, **mine) == len(everything)
        assert views.count(conn, user, see_private=False, **mine) == len(public)


def test_today_and_its_count_leave_the_private_item_out(conn, user, data):
    later = NOW + timedelta(minutes=1)

    assert ids(views.today(conn, user, later)) >= {data.shown.item, data.hidden.item}
    public = ids(views.today(conn, user, later, see_private=False))
    assert data.shown.item in public
    assert data.hidden.item not in public
    assert views.count_today(conn, user, later) == views.count_today(conn, user, later, see_private=False) + 1


def test_a_private_item_alone_is_not_found(conn, user, data):
    assert views.get(conn, user, data.hidden.item).item.is_private
    with pytest.raises(NotFound):
        views.get(conn, user, data.hidden.item, see_private=False)
    with as_user(conn, user):
        assert views.item_in(conn, user, data.hidden.item).id == data.hidden.item
        with pytest.raises(NotFound):
            views.item_in(conn, user, data.hidden.item, see_private=False)
        assert views.item_in(conn, user, data.shown.item, see_private=False).id == data.shown.item


def test_links_leave_the_private_item_out(conn, user, data):
    assert ids(views.get(conn, user, data.shown.item).links) == {data.hidden.item}
    assert views.get(conn, user, data.shown.item, see_private=False).links == []
    with as_user(conn, user):
        assert ids(views.linked_in(conn, user, data.shown.item)) == {data.hidden.item}
        assert views.linked_in(conn, user, data.shown.item, see_private=False) == []


def test_mentions_leave_the_private_item_out(conn, user, data):
    assert ids(views.get(conn, user, data.waiting).mentions) == {data.shown.item, data.hidden.item}
    assert ids(views.get(conn, user, data.waiting, see_private=False).mentions) == {data.shown.item}


def held(conn, user_id, title, amount, person_id, **fields):
    item_id = items.create(conn, user_id, NOW, title, people=[(person_id, "counterparty")], **fields).item_id
    ledger.set_money(conn, user_id, item_id, NOW, "held", "PEN")
    ledger.record(conn, user_id, item_id, NOW, "principal", Decimal(amount), f"test:{item_id}")
    return item_id


def test_totals_leave_the_private_money_out(conn, user, data):
    assert ledger.totals(conn, user).sums == {("owe", "PEN"): 130}
    assert ledger.totals(conn, user, see_private=False).sums == {("owe", "PEN"): 100}
    assert ledger.totals(conn, user, project_id=data.hidden.project).sums == {("owe", "PEN"): 30}
    assert ledger.totals(conn, user, project_id=data.hidden.project, see_private=False).sums == {}
    assert ledger.totals(conn, user, person_id=data.hidden.person, see_private=False).sums == {}


def test_a_private_item_of_unknown_amount_is_not_named(conn, user, data):
    item_id = items.create(conn, user, NOW, "Deuda", is_private=True).item_id
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")

    assert ledger.totals(conn, user).missing == [item_id]
    assert ledger.totals(conn, user, see_private=False).missing == []


def test_open_and_held_money_leave_the_private_item_out(conn, user, data):
    shown = held(conn, user, "Caja", "5", data.shown.person)
    hidden = held(conn, user, "Sobre", "7", data.hidden.person, is_private=True)
    everything = {row.item_id for row in ledger.open_balances(conn, user)}

    assert everything == {data.shown.item, data.hidden.item, shown, hidden}
    assert {row.item_id for row in ledger.open_balances(conn, user, see_private=False)} == {data.shown.item, shown}
    assert ledger.open_with(conn, user, data.hidden.person, "held") == [hidden]
    assert ledger.open_with(conn, user, data.hidden.person, "held", see_private=False) == []
    assert ledger.open_with(conn, user, data.shown.person, "held", see_private=False) == [shown]


@pytest.mark.parametrize("read", [ledger.balance, ledger.history])
def test_the_money_of_a_private_item_is_not_found(conn, user, data, read):
    assert read(conn, user, data.hidden.item)
    with pytest.raises(NotFound):
        read(conn, user, data.hidden.item, see_private=False)
    assert read(conn, user, data.shown.item, see_private=False) == read(conn, user, data.shown.item)


def test_a_wait_for_a_private_item_is_not_told(conn, user, data):
    assert follow_up.rhythm(conn, user, data.waiting).awaited_id == data.hidden.item
    assert follow_up.rhythm(conn, user, data.waiting, see_private=False).awaited_id is None

    follow_up.set_wait(conn, user, data.waiting, NOW, data.shown.item)

    assert follow_up.rhythm(conn, user, data.waiting, see_private=False).awaited_id == data.shown.item


def test_a_trip_review_leaves_the_private_item_out(conn, user, data):
    day = NOW.date() + timedelta(days=30)
    trip_id = availability.add_trip(conn, user, NOW, day, day).id

    def reviewed(**options):
        found = availability.review(conn, user, NOW, trip_id, **options)
        return {entry.item_id for part in (found.paused, found.due_inside, found.continues) for entry in part}

    everything = {data.shown.item, data.hidden.item, data.waiting}
    assert reviewed() == everything
    assert reviewed(see_private=False) == everything - {data.hidden.item}


KINDS = ["person", "project", "category"]
HIDDEN_NAMES = {"person": "Rosa", "project": "Salud", "category": "Cuidado"}


def uses(kind, entry_id):
    """The fields that make a new item use an entry."""
    return {"people": [(entry_id, "with")]} if kind == "person" else {f"{kind}_id": entry_id}


def visible(conn, user_id, kind):
    return {entry.id for entry in lists.entries(conn, user_id, kind, see_private=False)}


@pytest.mark.parametrize("kind", KINDS)
def test_a_name_used_only_by_private_items_is_hidden(conn, user, data, kind):
    hidden, name = getattr(data.hidden, kind), HIDDEN_NAMES[kind]

    assert hidden in {entry.id for entry in lists.entries(conn, user, kind)}
    assert hidden not in visible(conn, user, kind)
    assert lists.match(conn, user, kind, name) == [hidden]
    assert lists.match(conn, user, kind, name, see_private=False) == []
    with as_user(conn, user):
        assert lists.named_in(conn, user, kind, name) == [hidden]
        assert lists.named_in(conn, user, kind, name, see_private=False) == []
        with pytest.raises(NotFound):
            lists.require_visible_entry_in(conn, user, kind, hidden)


@pytest.mark.parametrize("kind", KINDS)
def test_a_name_a_public_item_or_no_item_uses_is_shown(conn, user, data, kind):
    shared, unused = getattr(data.shown, kind), lists.add(conn, user, kind, "Nadie")
    items.create(conn, user, NOW, "Secreto", is_private=True, **uses(kind, shared))

    assert visible(conn, user, kind) >= {shared, unused}
    with as_user(conn, user):
        for entry_id in (shared, unused):
            lists.require_visible_entry_in(conn, user, kind, entry_id)


@pytest.mark.parametrize("kind", KINDS)
def test_a_hidden_name_cannot_be_taken(conn, user, data, kind):
    hidden = getattr(data.hidden, kind)
    if kind != "category":
        lists.archive(conn, user, kind, hidden, NOW)
    before = lists.entries(conn, user, kind, archived=True)

    with as_user(conn, user), pytest.raises(ValueError) as refused:  # noqa: PT011  the class is checked below
        lists.take_in(conn, user, kind, HIDDEN_NAMES[kind], see_private=False)

    assert type(refused.value) is ValueError
    assert str(hidden) not in str(refused.value)
    assert lists.entries(conn, user, kind, archived=True) == before
    with as_user(conn, user):
        assert lists.take_in(conn, user, kind, HIDDEN_NAMES[kind]) == hidden


def test_a_choice_of_people_offers_no_hidden_one(conn, user, data):
    first = lists.add(conn, user, "person", "Rosa")

    with as_user(conn, user):
        assert lists.take_in(conn, user, "person", "Rosa", see_private=False) == first

    second = lists.add(conn, user, "person", "Rosa")
    with as_user(conn, user):
        with pytest.raises(SeveralPeople) as refused:
            lists.take_in(conn, user, "person", "Rosa", see_private=False)
        assert set(refused.value.people) == {first, second}
        with pytest.raises(SeveralPeople):
            lists.take_in(conn, user, "person", "Rosa", str(data.hidden.person), see_private=False)
