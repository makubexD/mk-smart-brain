"""Editing and linking items (spec-items.md sections 4 and 5)."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from zoneinfo import ZoneInfo

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from brain import items, occurrences, pacing
from brain.db.session import as_user, connect
from brain.errors import NotFound
from brain.lists import MAX_TEXT
from conftest import PASSWORDS, USER_A, USER_B
from seed import AT, row_id

ITEM, OTHER = row_id(USER_A, "item"), row_id(USER_A, "other item")
CATEGORY, PROJECT, PERSON = (row_id(USER_A, name) for name in ("category", "project", "person"))
LATER = AT + timedelta(days=1)
DAY = items.Day(date(2026, 3, 1), date(2026, 3, 1))
BACKWARDS = items.Day(date(2026, 3, 2), date(2026, 3, 1))


def app_connection(database):
    return connect(make_conninfo(database, user="app", password=PASSWORDS["app"]))


@pytest.fixture
def conn(seeded_database):
    with app_connection(seeded_database) as conn:
        yield conn


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        yield conn


def everything(admin):
    tables = ("item", "item_date", "item_person", "item_link")
    return [admin.execute(f"SELECT * FROM {table} ORDER BY user_id, id").fetchall() for table in tables]


def item(admin, columns, item_id=ITEM):
    return admin.execute(f"SELECT {columns} FROM item WHERE id = %s", [item_id]).fetchone()


def dates(admin, item_id=ITEM):
    query = "SELECT role, first_day FROM item_date WHERE item_id = %s ORDER BY role"
    return admin.execute(query, [item_id]).fetchall()


def people(admin):
    query = "SELECT role FROM item_person WHERE item_id = %s ORDER BY role"
    return [row[0] for row in admin.execute(query, [ITEM])]


def links(admin):
    query = "SELECT item_a, item_b FROM item_link WHERE user_id = %s"
    return admin.execute(query, [USER_A]).fetchall()


PAIR = (min(ITEM, OTHER), max(ITEM, OTHER))


def test_every_content_field_can_be_edited(conn, admin):
    items.edit(
        conn, USER_A, ITEM, LATER, title=" Luz ", note=" n ", category_id=None, project_id=PROJECT,
        is_private=True, urgent=True, proof="required", also_called=["recibo", "recibo"],
    )  # fmt: skip

    columns = "title, note, category_id, project_id, is_private, urgent, proof, also_called, updated_at, created_at"
    assert item(admin, columns) == ("Luz", "n", None, PROJECT, True, True, "required", ["recibo"], LATER, AT)


def test_a_done_item_can_be_edited(conn, admin):
    admin.execute("UPDATE item SET state = 'done', closed_at = %s WHERE id = %s", [AT, ITEM])

    items.edit(conn, USER_A, ITEM, LATER, note="pagado")

    assert item(admin, "note, state, closed_at") == ("pagado", "done", AT)


def test_the_source_text_is_never_changed(conn, admin):
    created = items.create(conn, USER_A, AT, "Pagar", source_text="pagar la luz").item_id

    items.edit(conn, USER_A, created, LATER, title="Otra", note="x")
    items.set_date(conn, USER_A, created, LATER, "due", DAY)
    items.add_person(conn, USER_A, created, LATER, PERSON, "for")
    items.remove_person(conn, USER_A, created, LATER, PERSON, "for")
    items.link(conn, USER_A, created, LATER, ITEM)
    items.unlink(conn, USER_A, created, LATER, ITEM)

    assert item(admin, "source_text", created) == ("pagar la luz",)


@pytest.mark.parametrize(
    "fields",
    [
        {"state": "done"},
        {"source_text": "x"},
        {"source_key": "x"},
        {"closed_at": AT},
        {"colour": "red"},
        {"title": "  "},
        {"proof": "maybe"},
        {"is_private": None},
        {"urgent": "yes"},
        {},
    ],
)
def test_an_edit_that_cannot_be_made_is_refused(conn, admin, fields):
    before = everything(admin)

    with pytest.raises(ValueError):
        items.edit(conn, USER_A, ITEM, LATER, **fields)

    assert everything(admin) == before


@pytest.mark.parametrize("fields", [{"category_id": "category"}, {"project_id": "project"}])
def test_another_users_category_or_project_is_not_found(conn, admin, fields):
    before = everything(admin)

    with pytest.raises(NotFound):
        items.edit(conn, USER_A, ITEM, LATER, **{k: row_id(USER_B, v) for k, v in fields.items()})

    assert everything(admin) == before


def test_a_date_is_set_replaced_and_removed(conn, admin):
    items.set_date(conn, USER_A, ITEM, LATER, "due", DAY)
    items.set_date(conn, USER_A, ITEM, LATER, "on", DAY)
    assert dates(admin) == [("due", DAY.first), ("on", DAY.first)]

    items.set_date(conn, USER_A, ITEM, LATER, "on", None)

    assert dates(admin) == [("due", DAY.first)]
    assert item(admin, "updated_at") == (LATER,)


def test_two_replacements_at_once_leave_one_date(seeded_database, conn, admin):
    later = items.Day(date(2026, 4, 1), date(2026, 4, 1))
    with app_connection(seeded_database) as second, ThreadPoolExecutor() as pool:
        with as_user(conn, USER_A):
            items.set_date_in(conn, USER_A, ITEM, LATER, "due", DAY)
            other = pool.submit(items.set_date, second, USER_A, ITEM, LATER, "due", later)
            deadline = time.monotonic() + 10
            while not admin.execute("SELECT count(*) FROM pg_locks WHERE NOT granted").fetchone()[0]:
                assert time.monotonic() < deadline and not other.done(), "the second did not wait"
                time.sleep(0.01)
        other.result(timeout=10)

    assert dates(admin) == [("due", later.first)]


def test_a_caught_bad_date_changes_nothing(conn, admin):
    before = everything(admin)

    with as_user(conn, USER_A), pytest.raises(ValueError):
        items.set_date_in(conn, USER_A, ITEM, LATER, "due", BACKWARDS)

    assert everything(admin) == before


def test_a_person_is_added_once_and_removed(conn, admin):
    items.add_person(conn, USER_A, ITEM, LATER, PERSON, "for")
    items.add_person(conn, USER_A, ITEM, LATER, PERSON, "for")
    assert people(admin) == ["for", "with"]

    items.remove_person(conn, USER_A, ITEM, LATER, PERSON, "with")

    assert people(admin) == ["for"]
    with pytest.raises(ValueError):
        items.add_person(conn, USER_A, ITEM, LATER, PERSON, "boss")


def test_a_caught_unknown_person_leaves_the_item_as_it_was(conn, admin):
    before = everything(admin)

    with as_user(conn, USER_A), pytest.raises(NotFound):
        items.add_person_in(conn, USER_A, ITEM, LATER, row_id(USER_B, "person"), "for")

    assert everything(admin) == before


@pytest.mark.parametrize("first, second", [(ITEM, OTHER), (OTHER, ITEM)])
def test_a_link_is_stored_once_whichever_side_asks(conn, admin, first, second):
    admin.execute("DELETE FROM item_link WHERE user_id = %s", [USER_A])

    items.link(conn, USER_A, first, LATER, second)
    items.link(conn, USER_A, second, LATER, first)

    assert links(admin) == [PAIR]
    assert [item(admin, "updated_at", i) for i in (ITEM, OTHER)] == [(LATER,), (LATER,)]

    items.unlink(conn, USER_A, second, LATER, first)
    assert links(admin) == []


def test_an_item_is_not_linked_to_itself(conn, admin):
    with pytest.raises(ValueError):
        items.link(conn, USER_A, ITEM, LATER, ITEM)


THEIRS, THEIR_OTHER = row_id(USER_B, "item"), row_id(USER_B, "other item")
THEIR_PERSON = row_id(USER_B, "person")


@pytest.mark.parametrize(
    "change",
    [
        lambda conn: items.edit(conn, USER_A, THEIRS, LATER, title="x"),
        lambda conn: items.set_date(conn, USER_A, THEIRS, LATER, "due", DAY),
        lambda conn: items.set_date(conn, USER_A, THEIRS, LATER, "due", None),
        lambda conn: items.add_person(conn, USER_A, THEIRS, LATER, THEIR_PERSON, "with"),
        lambda conn: items.remove_person(conn, USER_A, THEIRS, LATER, THEIR_PERSON, "with"),
        lambda conn: items.link(conn, USER_A, THEIRS, LATER, THEIR_OTHER),
        lambda conn: items.unlink(conn, USER_A, THEIRS, LATER, THEIR_OTHER),
        lambda conn: items.link(conn, USER_A, ITEM, LATER, THEIRS),
        lambda conn: items.unlink(conn, USER_A, ITEM, LATER, THEIRS),
    ],
    ids=["edit", "set date", "clear date", "add person", "remove person", "link", "unlink", "link to", "unlink from"],
)
def test_another_users_item_is_not_found(conn, admin, change):
    before = everything(admin)

    with pytest.raises(NotFound):
        change(conn)

    assert everything(admin) == before


@pytest.mark.parametrize("note, expected", [(None, "leche"), ("pan", "pan\nleche")])
def test_a_line_is_added_under_the_note(conn, admin, note, expected):
    items.edit(conn, USER_A, ITEM, AT, note=note)

    items.add_note(conn, USER_A, ITEM, LATER, "  leche  ")

    assert item(admin, "note, updated_at") == (expected, LATER)


def test_a_blank_line_is_refused(conn, admin):
    before = everything(admin)

    with pytest.raises(ValueError):
        items.add_note(conn, USER_A, ITEM, LATER, "  ")

    assert everything(admin) == before


def test_an_added_line_stays_one_line(conn, admin):
    items.edit(conn, USER_A, ITEM, AT, note="pan")

    items.add_note(conn, USER_A, ITEM, LATER, " leche\nfresca ")

    assert item(admin, "note")[0] == "pan\nleche fresca"


def test_a_note_grows_up_to_the_longest_text(conn, admin):
    items.edit(conn, USER_A, ITEM, AT, note="n" * (MAX_TEXT - 2))

    items.add_note(conn, USER_A, ITEM, LATER, "x")
    full = item(admin, "note")[0]
    with pytest.raises(ValueError):
        items.add_note(conn, USER_A, ITEM, LATER, "x")

    assert len(full) == MAX_TEXT
    assert item(admin, "note")[0] == full


def test_no_line_is_added_to_the_item_of_another_user(conn, admin):
    before = everything(admin)

    with pytest.raises(NotFound):
        items.add_note(conn, USER_B, ITEM, LATER, "leche")

    assert everything(admin) == before


def test_a_date_moved_off_the_calendar_is_refused():
    day = date(1900, 1, 1)
    with pytest.raises(ValueError, match="out of range"):
        occurrences.shifted(pacing.Dated(day, day), timedelta(days=-800_000), ZoneInfo("America/Lima"))
