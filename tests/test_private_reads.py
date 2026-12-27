"""Reads that leave private items out (spec-api.md section 5)."""

from datetime import timedelta

import pytest

import private_data
from brain import views
from brain.db.session import as_user
from brain.errors import NotFound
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
