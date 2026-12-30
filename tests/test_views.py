"""Viewing and listing items (spec-items.md sections 3 and 5)."""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from brain import accounts, follow_up, items, ledger, lists, states, views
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
    item_id = add(conn, "Pagar", category_id=CATEGORY, project_id=PROJECT, dates=dates, people=[(PERSON, "for")])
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


def test_excluded_items_leave_no_short_page(conn):
    ids = sorted(add(conn, f"item {number}") for number in range(5))
    skipped = {ids[0], ids[2]}

    pages = [views.listing(conn, USER_A, AT, exclude=skipped, limit=2, offset=offset) for offset in (0, 2)]

    assert [[item.id for item in page] for page in pages] == [[ids[1], ids[3]], [ids[4]]]
    assert views.count(conn, USER_A, exclude=skipped) == 3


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


TODAY = date(2026, 1, 10)  # of AT, in Lima
TOMORROW = AT + timedelta(days=1)
THIS_MORNING = AT - timedelta(hours=3)
LAST_NIGHT = AT - timedelta(hours=15)


@pytest.fixture
def admin(fresh_database, conn):
    with psycopg.connect(fresh_database, autocommit=True) as admin:
        yield admin


def next_at(admin, item_id, instant=None):
    """What the item reminds next, whatever the real rules say: each case sets only what it is about."""
    admin.execute("UPDATE follow_up SET next_fire_at = %s WHERE item_id = %s", [instant, item_id])


def quiet(conn, admin, title="x", at=AT, **fields):
    """An item with no reminder ahead."""
    item_id = add(conn, title, at, **fields)
    next_at(admin, item_id)
    return item_id


def message(admin, item_id, scheduled_for, status="pending", delivered_at=None, held_to=None, kind="reminder"):
    attempt = uuid4()
    admin.execute(
        "INSERT INTO follow_up_attempt (id, user_id, follow_up_id, scheduled_for, kind, fired_at)"
        " SELECT %s, user_id, id, %s, %s, %s FROM follow_up WHERE item_id = %s",
        [attempt, scheduled_for, kind, scheduled_for, item_id],
    )
    admin.execute(
        "INSERT INTO outbox (id, user_id, attempt_id, item_id, kind, scheduled_for, status, delivered_at, next_try_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
        [uuid4(), USER_A, attempt, item_id, kind, scheduled_for, status, delivered_at, held_to],
    )


def hoy(conn, at=AT, **options):
    return [item.title for item in views.today(conn, USER_A, at, **options)]


@pytest.mark.parametrize(
    "dates, found",
    [
        ({"due": day(1, 9)}, True),
        ({"due": items.At(AT - timedelta(minutes=1))}, True),
        ({"due": day(1, 10)}, True),
        ({"due": day(1, 1, date(2026, 1, 31))}, True),
        ({"due": day(1, 11)}, False),
        ({"due": items.At(TOMORROW)}, False),
        ({"on": day(1, 8, date(2026, 1, 12))}, True),
        ({"on": day(1, 9)}, False),
        ({"start": day(1, 10)}, True),
        ({"start": day(1, 9)}, False),
        ({"start": day(1, 10, date(2026, 1, 12))}, True),
        ({"start": day(1, 9, date(2026, 1, 10))}, False),
        ({}, False),
    ],
)
def test_today_by_date(conn, admin, dates, found):
    quiet(conn, admin, dates=dates)

    assert hoy(conn) == (["x"] if found else [])


@pytest.mark.parametrize(
    "instant, found",
    [(AT - timedelta(days=3), True), (AT + timedelta(hours=11), True), (TOMORROW, False)],
    ids=["past", "tonight", "tomorrow"],
)
def test_today_by_the_next_reminder(conn, admin, instant, found):
    next_at(admin, add(conn, "x"), instant)

    assert hoy(conn) == (["x"] if found else [])


@pytest.mark.parametrize(
    "row, found",
    [
        ({"scheduled_for": AT + timedelta(hours=9)}, True),
        ({"scheduled_for": THIS_MORNING, "held_to": TOMORROW}, False),
        ({"scheduled_for": LAST_NIGHT, "held_to": AT + timedelta(hours=1)}, True),
        ({"scheduled_for": TOMORROW}, False),
        ({"scheduled_for": THIS_MORNING, "status": "void"}, False),
        ({"scheduled_for": THIS_MORNING, "status": "failed"}, False),
        ({"scheduled_for": THIS_MORNING, "status": "sent", "delivered_at": THIS_MORNING}, True),
        ({"scheduled_for": THIS_MORNING, "status": "merged", "delivered_at": THIS_MORNING, "kind": "ask"}, True),
        ({"scheduled_for": THIS_MORNING, "status": "sent", "delivered_at": THIS_MORNING, "kind": "turn"}, True),
        ({"scheduled_for": LAST_NIGHT, "status": "sent", "delivered_at": THIS_MORNING}, True),
        ({"scheduled_for": LAST_NIGHT, "status": "sent", "delivered_at": LAST_NIGHT}, False),
    ],
    ids=["tonight", "held to tomorrow", "held to today", "for tomorrow", "void", "failed", "delivered", "merged ask",
         "turn", "scheduled last night", "delivered yesterday"],
)  # fmt: skip
def test_today_by_a_message(conn, admin, row, found):
    item_id = quiet(conn, admin)
    next_at(admin, item_id, TOMORROW)
    message(admin, item_id, **row)

    assert hoy(conn) == (["x"] if found else [])


def reminded(conn, admin, **fields):
    """An item reminded this morning, not answered."""
    item_id = quiet(conn, admin, at=LAST_NIGHT, **fields)
    message(admin, item_id, THIS_MORNING, "sent", THIS_MORNING)
    return item_id


def test_a_morning_check_row_alone_does_not_count(conn, admin):
    quiet(conn, admin)
    check = uuid4()
    admin.execute("INSERT INTO daily_check (id, user_id, day) VALUES (%s, %s, %s)", [check, USER_A, TODAY])
    admin.execute(
        "INSERT INTO outbox (id, user_id, daily_check_id, kind, scheduled_for) VALUES (%s, %s, %s, 'check', %s)",
        [uuid4(), USER_A, check, THIS_MORNING],
    )

    assert hoy(conn) == []


def test_an_answer_takes_a_reminded_item_out(conn, admin):
    item_id = reminded(conn, admin)
    assert hoy(conn) == ["x"]

    done = states.done(conn, USER_A, item_id, "k1", AT)
    states.undo_done(conn, USER_A, item_id, done.completion_id, AT)
    next_at(admin, item_id, TOMORROW)

    assert hoy(conn) == []


def test_moved_to_next_week_is_out(conn, admin):
    item_id = reminded(conn, admin, dates={"on": day(1, 10)})

    follow_up.reschedule(conn, USER_A, item_id, AT, TODAY + timedelta(days=7))
    next_at(admin, item_id, TOMORROW)

    assert hoy(conn) == []


@pytest.mark.parametrize("how", ["done", "skip"])
def test_a_daily_item_answered_today_is_out(conn, how):
    item_id = add(conn, "x", LAST_NIGHT, dates={"on": day(1, 10)})
    follow_up.set_repeat(conn, USER_A, item_id, LAST_NIGHT, 1, "day")
    assert hoy(conn) == ["x"]

    if how == "done":
        states.done(conn, USER_A, item_id, "k1", AT)
    else:
        assert follow_up.skip_once(conn, USER_A, item_id, AT, TODAY)

    assert hoy(conn) == []


@pytest.mark.parametrize("choice, found", [("tomorrow", False), ("hour", True)])
def test_a_snoozed_undated_item(conn, admin, choice, found):
    item_id = reminded(conn, admin)
    follow_up.set_pace(conn, USER_A, item_id, LAST_NIGHT, 2, "hour")

    follow_up.snooze(conn, USER_A, item_id, AT, choice, 0)

    assert hoy(conn) == (["x"] if found else [])


def test_an_item_due_today_stays_when_snoozed(conn):
    item_id = add(conn, "x", dates={"due": day(1, 10)})

    follow_up.snooze(conn, USER_A, item_id, AT, "tomorrow", 0)

    assert hoy(conn) == ["x"]


@pytest.mark.parametrize("state", ["done", "drop"])
def test_a_closed_item_is_not_of_today(conn, state):
    item_id = add(conn, "x", dates={"due": day(1, 10)})
    if state == "done":
        states.done(conn, USER_A, item_id, "k1", AT)
    else:
        states.drop(conn, USER_A, item_id, AT)

    assert hoy(conn) == []
    assert views.count_today(conn, USER_A, AT) == 0


def test_held_money_is_left_out_only_when_asked(conn):
    item_id = add(conn, "x", dates={"due": day(1, 10)}, people=[(PERSON, "for")])
    ledger.set_money(conn, USER_A, item_id, AT, "held", "PEN")

    for options, found in [({}, ["x"]), ({"without_held": True}, [])]:
        assert hoy(conn, **options) == found
        assert titles(conn, **options) == found
        assert views.count_today(conn, USER_A, AT, **options) == len(found)
        assert views.count(conn, USER_A, **options) == len(found)


def test_another_user_has_no_item_of_mine_today(conn):
    item_id = add(conn, "x", dates={"due": day(1, 10)})

    assert item_id not in [item.id for item in views.today(conn, USER_B, AT)]


@pytest.mark.parametrize(
    "at, found",
    [
        (datetime(2026, 1, 11, 4, 30, tzinfo=UTC), ["del 10"]),
        (datetime(2026, 1, 11, 5, 30, tzinfo=UTC), ["del 10", "del 11"]),
    ],
    ids=["23:30", "00:30"],
)
def test_today_turns_at_the_users_midnight(conn, admin, at, found):
    quiet(conn, admin, "del 10", dates={"due": day(1, 10)})
    quiet(conn, admin, "del 11", dates={"due": day(1, 11)})

    assert hoy(conn, at) == found


def test_the_order_of_today_its_overdue_flag_its_pages_and_its_count(conn, admin):
    next_at(admin, add(conn, "sin fecha"), AT)
    quiet(conn, admin, "hoy", dates={"on": day(1, 10)})
    quiet(conn, admin, "hora de hoy, pasada", dates={"due": items.At(AT - timedelta(hours=1))})
    quiet(conn, admin, "vencida", dates={"due": day(1, 2)})
    next_at(admin, add(conn, "futura", dates={"on": day(2, 1)}), AT)
    expected = ["vencida", "hora de hoy, pasada", "hoy", "futura", "sin fecha"]

    found = views.today(conn, USER_A, AT)

    assert [item.title for item in found] == expected
    assert [item.overdue for item in found] == [True, True, False, False, False]
    assert [t for offset in (0, 2, 4) for t in hoy(conn, limit=2, offset=offset)] == expected
    assert views.count_today(conn, USER_A, AT) == 5


# Today is 10 January in Lima. Each case: the dates of an item, and whether it is dated today.
DATED_TODAY = {
    "on today": ({"on": day(1, 10)}, True),
    "on around today": ({"on": day(1, 9, date(2026, 1, 11))}, True),
    "due around today": ({"due": day(1, 9, date(2026, 1, 11))}, True),
    "start today": ({"start": day(1, 10)}, True),
    "a clock time today": ({"on": items.At(AT)}, True),
    "start around today": ({"start": day(1, 9, date(2026, 1, 12))}, False),
    "due before": ({"due": day(1, 2)}, False),
    "on after": ({"on": day(2, 1)}, False),
    "no date": ({}, False),
}


@pytest.mark.parametrize("dates, expected", list(DATED_TODAY.values()), ids=list(DATED_TODAY))
def test_what_is_dated_today(conn, dates, expected):
    add(conn, "x", dates=dates)

    item = listed(conn)["x"]

    assert views.is_dated_today(item, ZoneInfo(LIMA), date(2026, 1, 10)) is expected


def test_today_is_ordered_by_group(conn, admin):
    next_at(admin, add(conn, "empezada", dates={"start": day(1, 1)}), AT)
    quiet(conn, admin, "hoy", dates={"on": day(1, 10)})
    quiet(conn, admin, "vencida", dates={"due": day(1, 2)})

    assert hoy(conn) == ["vencida", "hoy", "empezada"]


def test_the_order_of_today_agrees_with_python(conn, admin):
    for title, (dates, _) in DATED_TODAY.items():
        next_at(admin, add(conn, title, dates=dates), AT)
    zone, today = ZoneInfo(LIMA), date(2026, 1, 10)

    found = views.today(conn, USER_A, AT)

    groups = [0 if item.overdue else 1 if views.is_dated_today(item, zone, today) else 2 for item in found]
    assert len(found) == len(DATED_TODAY)
    assert groups == sorted(groups)


def test_today_uses_the_zone_of_the_user(conn, admin):
    quiet(conn, admin, dates={"due": day(1, 11)})
    accounts.set_timezone(conn, USER_A, "Pacific/Auckland", AT)  # already the 11th there
    next_at(admin, views.listing(conn, USER_A, AT)[0].id)

    assert AT.astimezone(ZoneInfo("Pacific/Auckland")).date() == date(2026, 1, 11)
    assert hoy(conn) == ["x"]


def test_the_closed_list_mixes_done_and_dropped(conn):
    first, second, third = add(conn, "uno"), add(conn, "dos"), add(conn, "tres")
    add(conn, "abierto")
    states.done(conn, USER_A, first, "k1", AT)
    states.drop(conn, USER_A, second, AT + timedelta(hours=1))
    states.done(conn, USER_A, third, "k2", AT + timedelta(hours=2))

    assert titles(conn, state="closed") == ["tres", "dos", "uno"]
    assert titles(conn, state="closed", limit=2, offset=2) == ["uno"]
    assert views.count(conn, USER_A, state="closed") == 3


def test_counts_take_the_filters_of_the_list(conn):
    add(conn, "a", category_id=CATEGORY, project_id=PROJECT, people=[(PERSON, "for")], dates={"due": day(2, 1)})
    add(conn, "b", category_id=CATEGORY)
    add(conn, "c")
    between = (date(2026, 2, 1), date(2026, 2, 1))

    all_filters = ({}, {"category_id": CATEGORY}, {"project_id": PROJECT}, {"person_id": PERSON}, {"between": between})
    for filters in all_filters:
        assert views.count(conn, USER_A, **filters) == len(titles(conn, **filters))
