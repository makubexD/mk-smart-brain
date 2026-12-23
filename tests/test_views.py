"""Viewing and listing items (spec-items.md sections 3 and 5)."""

from datetime import UTC, date, datetime, timedelta

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from brain import accounts, items, lists, states, views
from brain.db.session import connect
from brain.errors import NotFound
from conftest import PASSWORDS, USER_A, USER_B
from seed import SEEDS, row_id, seed

CATEGORY, PROJECT, PERSON = (row_id(USER_A, name) for name in ("category", "project", "person"))
AT = datetime(2026, 1, 10, 17, 0, tzinfo=UTC)
LIMA = "America/Lima"


@pytest.fixture
def conn(fresh_database):
    """User A with a category, a project and a person, and no items. User B has everything."""
    tables = list(SEEDS)
    with psycopg.connect(fresh_database) as admin:
        seed(admin, USER_B)
        for table in tables[: tables.index("person") + 1]:
            SEEDS[table](admin, USER_A)
    with connect(make_conninfo(fresh_database, user="app", password=PASSWORDS["app"])) as conn:
        yield conn


def add(conn, title, at=AT, **fields):
    return items.create(conn, USER_A, at, title, **fields).item_id


def day(month, number, last=None):
    first = date(2026, month, number)
    return items.Day(first, last or first)


def titles(conn, at=AT, **filters):
    return [item.title for item in views.listing(conn, USER_A, at, **filters)]


def listed(conn, at=AT, **filters):
    return {item.title: item for item in views.listing(conn, USER_A, at, **filters)}


def test_an_item_is_viewed_with_everything_on_it(conn):
    dates = {"due": day(2, 1), "on": items.At(AT)}
    item_id = add(
        conn, "Pagar", category_id=CATEGORY, project_id=PROJECT, dates=dates, people=[(PERSON, "for")]
    )
    done = states.done(conn, USER_A, item_id, "k1", AT)
    states.undo_done(conn, USER_A, item_id, done.completion_id, AT)

    view = views.get(conn, USER_A, item_id)

    assert (view.item.title, view.item.state, view.item.dates) == ("Pagar", "open", dates)
    assert (view.category.name, view.project.name) == ("Casa", "Obra")
    assert [(person.name, role) for person, role in view.people] == [("Ana", "for")]
    assert [(c.id, c.undone_at) for c in view.completions] == [(done.completion_id, AT)]
    assert (view.links, view.mentions) == ([], [])


def test_a_day_does_not_move_with_the_zone(conn):
    item_id = add(conn, "Viaje", dates={"on": day(3, 5)})

    accounts.set_timezone(conn, USER_A, "Pacific/Auckland", AT)

    assert views.get(conn, USER_A, item_id).item.dates == {"on": day(3, 5)}


@pytest.mark.parametrize(
    "at, overdue",
    [(datetime(2026, 3, 1, 4, 30, tzinfo=UTC), False), (datetime(2026, 3, 1, 5, 0, tzinfo=UTC), True)],
    ids=["23:30 on the last day", "00:00 the next day"],
)
def test_a_range_is_overdue_after_its_last_day_in_the_users_zone(conn, at, overdue):
    add(conn, "Febrero", dates={"due": day(2, 1, date(2026, 2, 28))})

    item = listed(conn, at)["Febrero"]

    assert item.overdue is overdue
    assert views.is_overdue(item, LIMA, at) is overdue


def test_what_is_overdue(conn):
    add(conn, "sin fecha")
    add(conn, "hora pasada", dates={"due": items.At(AT - timedelta(seconds=1))})
    add(conn, "hora futura", dates={"due": items.At(AT + timedelta(seconds=1))})
    add(conn, "otro rol", dates={"on": day(1, 1), "start": day(1, 1)})

    assert {title for title, item in listed(conn).items() if item.overdue} == {"hora pasada"}


@pytest.mark.parametrize("state, close", [("done", "done"), ("dropped", "drop")])
def test_a_closed_item_is_listed_only_when_asked_and_is_never_overdue(conn, state, close):
    item_id = add(conn, "Pagar", dates={"due": day(1, 1)})
    if close == "done":
        states.done(conn, USER_A, item_id, "k1", AT)
    else:
        states.drop(conn, USER_A, item_id, AT)

    assert titles(conn) == []
    assert titles(conn, state=state) == ["Pagar"]
    assert listed(conn, state=state)["Pagar"].overdue is False


def test_the_order_of_the_open_list(conn):
    add(conn, "sin fecha, nueva", at=AT + timedelta(days=1))
    add(conn, "sin fecha, vieja")
    add(conn, "due manda", dates={"start": day(1, 1), "on": day(1, 2), "due": day(4, 1)})
    add(conn, "on antes que start", dates={"start": day(1, 1), "on": day(3, 1)})
    add(conn, "start", dates={"start": day(2, 15)})
    add(conn, "rango", dates={"due": day(2, 1, date(2026, 5, 1))})
    # 2 February in UTC, still 1 February in Lima: it ties with the range, and was made later.
    add(conn, "instante", at=AT + timedelta(days=1), dates={"due": items.At(datetime(2026, 2, 2, 3, tzinfo=UTC))})
    add(conn, "vencida", dates={"due": day(1, 1)})

    assert titles(conn) == [
        "vencida", "rango", "instante", "start", "on antes que start", "due manda",
        "sin fecha, vieja", "sin fecha, nueva",
    ]  # fmt: skip


def test_each_filter_alone_and_together(conn):
    add(conn, "todo", category_id=CATEGORY, project_id=PROJECT, people=[(PERSON, "for")], dates={"due": day(2, 1)})
    add(conn, "categoria", category_id=CATEGORY)
    add(conn, "proyecto", project_id=PROJECT)
    add(conn, "persona", people=[(PERSON, "from"), (PERSON, "with")])
    add(conn, "fecha", dates={"on": day(2, 1)})
    both = (date(2026, 1, 31), date(2026, 2, 1))

    assert sorted(titles(conn, category_id=CATEGORY)) == ["categoria", "todo"]
    assert sorted(titles(conn, project_id=PROJECT)) == ["proyecto", "todo"]
    assert sorted(titles(conn, person_id=PERSON)) == ["persona", "todo"]
    assert sorted(titles(conn, between=both)) == ["fecha", "todo"]
    assert titles(conn, category_id=CATEGORY, project_id=PROJECT, person_id=PERSON, between=both) == ["todo"]


@pytest.mark.parametrize(
    "between, found",
    [
        ((date(2026, 2, 1), date(2026, 2, 1)), ["instante", "rango"]),
        ((date(2026, 2, 2), date(2026, 2, 2)), ["rango"]),
        ((date(2026, 1, 1), date(2026, 1, 31)), []),
    ],
)
def test_between_uses_the_users_day(conn, between, found):
    add(conn, "instante", dates={"due": items.At(datetime(2026, 2, 2, 3, tzinfo=UTC))})
    add(conn, "rango", dates={"on": day(2, 1, date(2026, 2, 5))})

    assert sorted(titles(conn, between=between)) == found


@pytest.mark.parametrize("state", ["open", "done"])
def test_pages_neither_repeat_nor_skip(conn, state):
    ids = [add(conn, f"item {number}") for number in range(5)]
    if state == "done":
        for item_id in ids:
            states.done(conn, USER_A, item_id, f"k{item_id}", AT)

    pages = [views.listing(conn, USER_A, AT, state=state, limit=2, offset=offset) for offset in (0, 2, 4)]

    assert [item.id for page in pages for item in page] == sorted(ids)


def test_the_last_closed_comes_first(conn):
    for number, name in enumerate(("antes", "después")):
        states.drop(conn, USER_A, add(conn, name), AT + timedelta(hours=number))

    assert titles(conn, state="dropped") == ["después", "antes"]


@pytest.mark.parametrize("filters", [{"state": "all"}, {"between": (date(2026, 2, 2), date(2026, 2, 1))}])
def test_a_filter_that_makes_no_sense_is_refused(conn, filters):
    with pytest.raises(ValueError):
        views.listing(conn, USER_A, AT, **filters)


def test_a_link_is_seen_from_both_sides(conn):
    first, second = add(conn, "Pasaje"), add(conn, "Maleta")
    items.link(conn, USER_A, first, AT, second)

    assert [item.id for item in views.get(conn, USER_A, first).links] == [second]
    assert [item.id for item in views.get(conn, USER_A, second).links] == [first]


def test_a_removed_category_leaves_its_items(conn):
    item_id = add(conn, "Pagar", category_id=CATEGORY)

    lists.remove_category(conn, USER_A, CATEGORY)

    assert views.get(conn, USER_A, item_id).category is None
    assert titles(conn) == ["Pagar"]


def mentioned(conn, item_id):
    return sorted(item.title for item in views.get(conn, USER_A, item_id).mentions)


def test_mentions_are_whole_words_in_a_title_or_note(conn):
    trip = add(conn, "Viaje a Piura", also_called=["vuelo", "año"])
    add(conn, "Comprar pasaje", note="para el  VIAJE a píura")
    add(conn, "Cambiar vuelo")
    add(conn, "Vuelos baratos")
    add(conn, "El ano que viene")

    assert mentioned(conn, trip) == ["Cambiar vuelo", "Comprar pasaje"]


@pytest.mark.parametrize("how", ["linked", "done"])
def test_a_mention_disappears_once_linked_or_closed(conn, how):
    trip = add(conn, "Viaje")
    other = add(conn, "Maleta para el viaje")
    assert mentioned(conn, trip) == ["Maleta para el viaje"]

    if how == "linked":
        items.link(conn, USER_A, trip, AT, other)
    else:
        states.done(conn, USER_A, other, "k1", AT)

    assert mentioned(conn, trip) == []


def test_a_title_with_no_letter_or_digit_mentions_nothing(conn):
    question = add(conn, "?")
    add(conn, "Llamar a Ana ?")

    assert mentioned(conn, question) == []


def test_another_user_sees_nothing(conn):
    item_id = add(conn, "Pagar")

    with pytest.raises(NotFound):
        views.get(conn, USER_B, item_id)
    assert item_id not in [item.id for item in views.listing(conn, USER_B, AT)]
    assert views.listing(conn, USER_B, AT, category_id=CATEGORY) == []
