from datetime import UTC, date, datetime

import psycopg
import pytest

from brain import capture_store, follow_up, items, ledger, lists
from brain.db.session import as_user
from brain.errors import NotFound
from brain.parse import Part
from conftest import USER_A, USER_B, connect
from seed import SEEDS

AT = datetime(2026, 1, 10, 17, 0, tzinfo=UTC)


@pytest.fixture
def app(fresh_database):
    with psycopg.connect(fresh_database) as conn:
        for user_id in (USER_A, USER_B):
            SEEDS["app_user"](conn, user_id)
    with connect(fresh_database, "app") as conn:
        yield conn


def test_parts_are_saved_and_read_back(app):
    parts = [(Part("urgent", {}, ((0, 7),)), "applied"), (Part("amount", {"amount": "50.50"}), "offered")]
    with as_user(app, USER_A):
        added = capture_store.add_in(app, USER_A, AT, "telegram:1:0", None, parts)
    with as_user(app, USER_A):
        assert capture_store.parts_in(app, USER_A, "telegram:1:0", lock=True) == added
        assert capture_store.part_in(app, USER_A, added[1].id) == added[1]
        capture_store.set_status_in(app, USER_A, added[1].id, "confirmed")
        assert capture_store.part_in(app, USER_A, added[1].id).status == "confirmed"
    assert "50.50" not in repr(added)


def test_another_users_part_is_not_found(app):
    with as_user(app, USER_A):
        [added] = capture_store.add_in(app, USER_A, AT, "telegram:1:0", None, [(Part("urgent", {}), "applied")])

    with pytest.raises(NotFound), as_user(app, USER_B):
        capture_store.part_in(app, USER_B, added.id)


@pytest.mark.parametrize(
    "query",
    [
        "DELETE FROM capture_part",
        "UPDATE capture_part SET value = '{}'",
        "UPDATE capture_part SET spans = '[]'",
        "UPDATE capture_part SET item_id = NULL",
    ],
)
def test_app_cannot_delete_or_change_a_part(app, query):
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_user(app, USER_A):
        app.execute(query)


def known(conn):
    with as_user(conn, USER_A):
        return capture_store.known_in(conn, USER_A)


def test_known_holds_what_is_live(app):
    before = known(app)
    ana = lists.add(app, USER_A, "person", "Ana", ["mi hermana"])
    gone = lists.add(app, USER_A, "person", "Zoe")
    lists.archive(app, USER_A, "person", gone, AT)
    flat = lists.add(app, USER_A, "project", "remodelación", ["obra"])

    after = known(app)

    assert (ana, ["Ana", "mi hermana"]) in after.people
    assert len(after.people) == len(before.people) + 1
    assert [each for each in after.projects if each[0] == flat] == [(flat, "remodelación"), (flat, "obra")]


def test_known_holds_the_work_words(app):
    lists.add(app, USER_A, "category", "Trabajo", ["informe"])

    assert known(app).work_words == ["informe"]


def test_known_holds_the_pay_item(app):
    pay = items.create(app, USER_A, AT, "Cobrar sueldo", dates={"on": items.Day(date(2026, 1, 30), date(2026, 1, 30))})
    items.create(app, USER_A, AT, "Pensar en el sueldo")
    follow_up.set_repeat(app, USER_A, pay.item_id, AT, 1, "month")

    assert known(app).pay_items == [pay.item_id]


def test_known_holds_the_open_held_items(app):
    mum = lists.add(app, USER_A, "person", "mamá")
    kept = items.create(app, USER_A, AT, "guardar", people=[(mum, "counterparty")]).item_id
    ledger.set_money(app, USER_A, kept, AT, "held", "USD")

    assert known(app).held == [(kept, mum, "USD")]
    assert "mamá" not in repr(known(app))
