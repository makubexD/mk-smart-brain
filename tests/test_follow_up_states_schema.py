"""The database functions on repeating items, called as `app` (spec-follow-up.md section 6, spec-ledger.md section 4;
B6, B7, B17, M16, M23)."""

import uuid
from datetime import UTC, date, datetime

import psycopg
import pytest

from brain.db.session import as_user
from conftest import USER_A, connect
from seed import AT, SEEDS, row_id

# OTHER has no money, date or follow-up until a test gives it them.
OTHER = row_id(USER_A, "other item")
DAY, DUE = date(2026, 1, 2), date(2026, 1, 15)


@pytest.fixture
def app(seeded_database):
    with connect(seeded_database, "app") as conn:
        conn.execute("SELECT set_config('app.user_id', %s, false)", [str(USER_A)])
        yield conn


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        yield conn


def repeats(app, repeat_from="date"):
    app.execute(
        "INSERT INTO follow_up (id, user_id, item_id, repeat_every, repeat_unit, repeat_from, repeat_anchor,"
        " created_at) VALUES (%s, %s, %s, 1, 'month', %s, %s, %s)",
        [uuid.uuid4(), USER_A, OTHER, repeat_from, DUE, AT],
    )


def dated(app, role="due", day=DUE, at=None):
    app.execute(
        "INSERT INTO item_date (id, user_id, item_id, role, first_day, last_day, at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s)",
        [uuid.uuid4(), USER_A, OTHER, role, day, day, at],
    )


def money(app, direction="owe"):
    app.execute("SELECT set_money(%s, %s, %s, 'PEN', NULL)", [OTHER, uuid.uuid4(), direction])


def record(app, entry_type="occurrence_payment", key=None, occurrence_on=None):
    query = "SELECT record_entry(%s, %s, %s, %s, 80, 'PEN', %s, %s, %s, %s)"
    params = [OTHER, uuid.uuid4(), uuid.uuid4(), entry_type, DAY, key or str(uuid.uuid4()), AT, occurrence_on]
    return app.execute(query, params).fetchone()[0]


def reverse(app, entry_id):
    query = "SELECT reverse_entry(%s, %s, %s, %s, %s)"
    return app.execute(query, [entry_id, uuid.uuid4(), str(uuid.uuid4()), DAY, AT]).fetchone()[0]


def complete(app, key="k1", occurrence_on=None):
    query = "SELECT complete_item(%s, %s, %s, %s, %s, %s)"
    return app.execute(query, [OTHER, uuid.uuid4(), key, DAY, AT, occurrence_on]).fetchone()[0]


def reopen(app, completion_id):
    return app.execute("SELECT reopen_item(%s, %s, %s)", [OTHER, completion_id, AT]).fetchone()[0]


def state(admin):
    return admin.execute("SELECT state, closed_at FROM item WHERE id = %s", [OTHER]).fetchone()


def completions(admin):
    query = "SELECT occurrence_on, undone_at IS NOT NULL FROM completion WHERE item_id = %s ORDER BY occurrence_on"
    return admin.execute(query, [OTHER]).fetchall()


def refused(code, call, *args, **kwargs):
    with pytest.raises(psycopg.Error) as error:
        call(*args, **kwargs)
    assert error.value.sqlstate == code, error.value


def test_b7_two_occurrences_leave_the_item_open(app, admin):
    repeats(app)

    assert complete(app, "k1", DAY)
    assert complete(app, "k2", DUE)

    assert state(admin) == ("open", None)
    assert completions(admin) == [(DAY, False), (DUE, False)]


def test_b6_the_same_key_twice_is_one_completion(app, admin):
    repeats(app)
    first = complete(app, occurrence_on=DUE)

    assert complete(app, occurrence_on=DUE) == first
    assert completions(admin) == [(DUE, False)]


def test_b17_an_undo_tapped_twice(app, admin):
    repeats(app)
    completion_id = complete(app, occurrence_on=DUE)

    assert reopen(app, completion_id) is True
    assert reopen(app, completion_id) is False
    assert (state(admin), completions(admin)) == (("open", None), [(DUE, True)])


@pytest.mark.parametrize(
    "dates, expected",
    [
        ([{"role": "start", "day": DAY}, {"role": "on", "day": DUE}], DUE),
        ([{"role": "on", "day": DAY}, {"role": "due", "day": DUE}], DUE),
        ([{"role": "start", "day": DAY}], DAY),
        # 03:00 UTC is the evening before in Lima.
        ([{"role": "on", "day": None, "at": datetime(2026, 1, 15, 3, tzinfo=UTC)}], date(2026, 1, 14)),
    ],
    ids=["on over start", "due over on", "start", "a clock time"],
)
def test_an_occurrence_left_out_is_the_repeating_date(app, admin, dates, expected):
    repeats(app)
    for fields in dates:
        dated(app, **fields)

    complete(app)

    assert completions(admin) == [(expected, False)]


def test_a_one_off_still_closes(app, admin):
    dated(app)

    complete(app)

    assert state(admin) == ("done", AT)
    assert completions(admin) == [(None, False)]


@pytest.mark.parametrize("direction", ["owe", "owed"])
def test_m16_two_payments_close_two_occurrences(app, admin, direction):
    money(app, direction)
    repeats(app)

    record(app, occurrence_on=DAY)
    record(app, occurrence_on=DUE)

    assert state(admin) == ("open", None)
    assert completions(admin) == [(DAY, False), (DUE, False)]
    assert admin.execute("SELECT count(*) FROM ledger_entry WHERE item_id = %s", [OTHER]).fetchone()[0] == 2


def test_m23_payments_of_a_bill_change_no_sum(app, admin):
    money(app)
    repeats(app)
    total = "SELECT sum(outstanding) FROM item_balance WHERE direction = 'owe' AND user_id = %s"
    before = admin.execute(total, [USER_A]).fetchone()

    record(app)
    record(app)

    assert admin.execute(total, [USER_A]).fetchone() == before


def test_a_payment_sent_again_is_the_first_entry(app, admin):
    money(app)
    repeats(app)
    dated(app)
    first = record(app, key="pay")

    assert record(app, key="pay") == first
    assert completions(admin) == [(DUE, False)]


def test_a_reversed_payment_undoes_its_completion(app, admin):
    money(app)
    repeats(app)
    first = record(app, occurrence_on=DAY)
    record(app, occurrence_on=DUE)

    assert reverse(app, first)

    assert state(admin) == ("open", None)
    assert completions(admin) == [(DAY, True), (DUE, False)]


def test_the_completion_of_a_live_payment_is_not_undone(app, admin):
    money(app)
    repeats(app)
    record(app, occurrence_on=DUE)
    completion_id = admin.execute("SELECT id FROM completion WHERE item_id = %s", [OTHER]).fetchone()[0]

    refused("LG003", reopen, app, completion_id)


def test_a_one_off_takes_no_occurrence_payment(app):
    money(app)

    refused("LG009", record, app)


@pytest.mark.parametrize("entry_type", ["principal", "adjustment_up", "repayment", "write_off"])
def test_a_repeating_item_takes_only_occurrence_payments(app, entry_type):
    money(app)
    repeats(app)

    refused("LG009", record, app, entry_type)


@pytest.mark.parametrize("direction", ["held", "advance"])
def test_a_repeating_item_of_held_money_or_an_advance_takes_no_payment(app, admin, direction):
    # `set_money` refuses this pair, so the rows are written the other way round.
    money(app, direction)
    repeats(app)

    refused("LG009", record, app)


@pytest.mark.parametrize("direction", ["held", "advance"])
def test_a_repeating_item_takes_no_held_money_or_advance(app, direction):
    repeats(app)

    refused("LG014", money, app, direction)


@pytest.mark.parametrize("direction", ["owe", "owed", "held", "advance"])
def test_an_item_that_repeats_from_done_takes_no_money(app, direction):
    repeats(app, "done")

    refused("LG014", money, app, direction)


def test_an_occurrence_that_python_cannot_read_is_refused(fresh_database: str) -> None:
    with psycopg.connect(fresh_database) as admin:
        SEEDS["app_user"](admin, USER_A)
        SEEDS["category"](admin, USER_A)
        SEEDS["item"](admin, USER_A)
        item_id = admin.execute("SELECT id FROM item").fetchone()[0]

    query = "SELECT complete_item(%s, %s, 'k', date '2026-01-01', now(), date 'infinity')"
    with (
        connect(fresh_database, "app") as conn,
        pytest.raises(psycopg.errors.InvalidParameterValue),
        as_user(conn, USER_A),
    ):
        conn.execute(query, [item_id, uuid.uuid4()])
