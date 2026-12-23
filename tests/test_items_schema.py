"""The item tables: what the database itself refuses (spec-items.md section 2)."""

import uuid
from datetime import date

import psycopg
import pytest

from conftest import USER_A, USER_B, connect
from seed import AT, row_id

DAY, NEXT_DAY = date(2026, 1, 1), date(2026, 1, 2)
ITEM, OTHER = row_id(USER_A, "item"), row_id(USER_A, "other item")


@pytest.fixture
def app(seeded_database):
    """`app`, acting as user A."""
    with connect(seeded_database, "app") as conn:
        conn.execute("SELECT set_config('app.user_id', %s, false)", [str(USER_A)])
        yield conn


def add(conn, table, **values):
    """Insert one row of user A's."""
    values = {"id": uuid.uuid4(), "user_id": USER_A} | values
    marks = ", ".join(["%s"] * len(values))
    conn.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({marks})", list(values.values()))


def add_item(conn, **values):
    add(conn, "item", **{"title": "Pagar", "created_at": AT, "updated_at": AT} | values)


@pytest.mark.parametrize("column, table", [("category_id", "category"), ("project_id", "project")])
def test_another_users_category_or_project_is_refused(app, column, table):
    add_item(app, **{column: row_id(USER_A, table)})  # control

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        add_item(app, **{column: row_id(USER_B, table)})


def test_another_users_person_is_refused(app):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        add(app, "item_person", item_id=ITEM, person_id=row_id(USER_B, "person"), role="for")


@pytest.mark.parametrize(
    "query",
    [
        "UPDATE item SET state = 'done'",
        "UPDATE item SET closed_at = now()",
        "UPDATE item SET source_text = 'x'",
        "UPDATE item SET source_key = 'x'",
        "DELETE FROM item",
        "INSERT INTO completion DEFAULT VALUES",
        "DELETE FROM completion",
        "UPDATE completion SET item_id = item_id",
        "UPDATE completion SET done_on = done_on",
        "UPDATE completion SET occurrence_on = occurrence_on",
        "UPDATE completion SET request_key = request_key",
        "UPDATE completion SET recorded_at = recorded_at",
        "UPDATE completion SET undone_at = now()",
    ],
)
def test_app_may_not(app, query):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app.execute(query)


def test_app_may_correct_a_completion_note(app):
    assert app.execute("UPDATE completion SET note = 'x'").rowcount == 1


def test_deleting_a_category_leaves_its_items_uncategorised(app):
    assert app.execute("DELETE FROM category").rowcount == 1

    assert app.execute("SELECT user_id, category_id FROM item").fetchall() == [(USER_A, None)] * 2


@pytest.mark.parametrize(
    "values",
    [
        {},
        {"first_day": DAY},
        {"last_day": DAY},
        {"at": AT, "first_day": DAY},
        {"at": AT, "last_day": DAY},
        {"first_day": NEXT_DAY, "last_day": DAY},
    ],
    ids=["empty", "first only", "last only", "at and first", "at and last", "backwards"],
)
def test_a_bad_date_is_refused(app, values):
    with pytest.raises(psycopg.errors.CheckViolation):
        add(app, "item_date", item_id=ITEM, role="start", **values)


@pytest.mark.parametrize("values", [{"at": AT}, {"first_day": DAY, "last_day": NEXT_DAY}], ids=["at", "range"])
def test_a_good_date_is_accepted(app, values):
    add(app, "item_date", item_id=ITEM, role="start", **values)


@pytest.mark.parametrize("state, closed_at", [("open", AT), ("done", None), ("dropped", None)])
def test_closed_at_goes_with_the_state(seeded_database, state, closed_at):
    with psycopg.connect(seeded_database) as admin, pytest.raises(psycopg.errors.CheckViolation):
        admin.execute("UPDATE item SET state = %s, closed_at = %s", [state, closed_at])


@pytest.mark.parametrize(
    "item_a, item_b, error",
    [
        (max(ITEM, OTHER), min(ITEM, OTHER), psycopg.errors.CheckViolation),
        (ITEM, ITEM, psycopg.errors.CheckViolation),
        (min(ITEM, OTHER), max(ITEM, OTHER), psycopg.errors.UniqueViolation),
    ],
    ids=["reversed", "to itself", "twice"],
)
def test_a_bad_link_is_refused(app, item_a, item_b, error):
    with pytest.raises(error):
        add(app, "item_link", item_a=item_a, item_b=item_b)


@pytest.mark.parametrize("table, name", [("category", "CASA"), ("project", "obra")])
def test_a_name_is_unique_ignoring_case(app, table, name):
    with pytest.raises(psycopg.errors.UniqueViolation):
        add(app, table, name=name)


def test_a_source_key_is_used_once(app):
    add_item(app, source_key="m1")

    with pytest.raises(psycopg.errors.UniqueViolation):
        add_item(app, source_key="m1")


def test_items_without_a_source_key_are_accepted(app):
    add_item(app)
    add_item(app)


@pytest.mark.parametrize("table", ["category", "project", "person", "item"])
@pytest.mark.parametrize("column, value", [("name", " \t\n"), ("also_called", ["casa", None]), ("also_called", None)])
def test_a_blank_name_or_a_null_word_is_refused(app, table, column, value):
    error = psycopg.errors.NotNullViolation if value is None else psycopg.errors.CheckViolation
    if table == "item":
        column = "title" if column == "name" else column
        with pytest.raises(error):
            add_item(app, **{column: value})
    else:
        with pytest.raises(error):
            add(app, table, **{"name": "Nuevo", column: value})
