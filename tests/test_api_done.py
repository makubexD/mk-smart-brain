"""spec-api.md sections 5 and 6.2: `POST /v1/items/{id}/done` (R7, R8)."""

import json
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from psycopg.conninfo import make_conninfo

from api_client import get, request, settings
from brain import follow_up, items, ledger, lists, states
from brain.api import database as api_database
from brain.api.app import create_app
from brain.clock import FixedClock
from conftest import PASSWORDS
from test_api_lists import make_key  # noqa: F401  fixture
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures

TODAY = NOW.date()
YESTERDAY = TODAY - timedelta(days=1)


@pytest.fixture
def clock():
    return FixedClock(NOW)


@pytest.fixture
def app(database, clock):
    configured = settings(app_dsn=make_conninfo(database, user="app", password=PASSWORDS["app"]))
    return create_app(api_database.opener(configured), clock, configured)


@pytest.fixture
def headers(make_key, user):
    keys = {}

    def headers(see_private=False):
        if see_private not in keys:
            keys[see_private] = make_key(user, see_private)
        return {"authorization": f"Bearer {keys[see_private]}"}

    return headers


@pytest.fixture
def read(app, headers):
    def read(item_id):
        response = get(app, f"/v1/items/{item_id}", headers=headers(see_private=True))
        assert response.status_code == 200, response.json()
        return response.json()

    return read


@pytest.fixture
def post(app, clock, headers, read):
    """`POST /v1/items/{id}/{action}` with the item's version of now, unless another is given; the clock then moves
    on.
    """

    def post(item_id, action, key="one", version=None, **body):
        body["version"] = version or read(item_id)["version"]
        clock.advance(timedelta(seconds=1))
        sent = headers() | {"content-type": "application/json", "idempotency-key": key}
        return request(app, "POST", f"/v1/items/{item_id}/{action}", content=json.dumps(body), headers=sent)

    return post


@pytest.fixture
def done(post):
    return lambda item_id, key="one", version=None, **body: post(item_id, "done", key, version, **body)


def create(conn, user, due=None, **fields):
    dates = {"due": items.Day(due, due)} if due else None
    return items.create(conn, user, NOW, "Pagar luz", dates=dates, **fields).item_id


def with_money(conn, user, direction="owe"):
    people = []
    if direction == "held":
        people = [(lists.add(conn, user, "person", "Ana"), "counterparty")]
    item_id = create(conn, user, people=people)
    ledger.set_money(conn, user, item_id, NOW, direction, "PEN")
    ledger.record(conn, user, item_id, NOW, "principal", Decimal(100), f"test:{item_id}")
    return item_id


def bill(conn, user):
    item_id = create(conn, user, due=TODAY)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "month")
    return item_id


def completions(admin, item_id):
    query = "SELECT id, done_on FROM completion WHERE item_id = %s"
    return [(str(found_id), done_on) for found_id, done_on in admin.execute(query, [item_id])]


def entries(admin, item_id):
    query = "SELECT entry_type, amount, occurred_on FROM ledger_entry WHERE item_id = %s ORDER BY recorded_at"
    return admin.execute(query, [item_id]).fetchall()


def assert_answer(response, status, body):
    assert (response.status_code, response.json()) == (status, body)


def refused(reason, **fields):
    return {"error": "refused", "reason": reason} | fields


@pytest.mark.parametrize("day", [None, YESTERDAY])
def test_a_plain_item_is_done(conn, user, admin, done, read, day):
    item_id = create(conn, user)

    response = done(item_id, **({} if day is None else {"done_on": day.isoformat()}))

    [(completion_id, done_on)] = completions(admin, item_id)
    now = read(item_id)
    assert now["state"] == "done"
    assert_answer(response, 200, {"id": str(item_id), "version": now["version"], "completion_id": completion_id})
    assert done_on == (day or TODAY)


def test_a_day_after_today_is_refused(conn, user, admin, done):
    item_id = create(conn, user)

    response = done(item_id, done_on=(TODAY + timedelta(days=1)).isoformat())

    assert_answer(response, 422, {"error": "invalid"})
    assert completions(admin, item_id) == []


@pytest.mark.parametrize("how", ["done", "dropped"])
def test_a_closed_item_is_not_open(conn, user, done, how):
    item_id = create(conn, user)
    if how == "done":
        states.done(conn, user, item_id, "bot", NOW)
    else:
        states.drop(conn, user, item_id, NOW)

    assert_answer(done(item_id), 409, refused("not_open", state=how))


def test_a_balance_is_asked_about_and_then_paid(conn, user, admin, done, read):
    item_id = with_money(conn, user)

    asked = done(item_id)
    seen = read(item_id)["money"]["revision"]
    paid = done(item_id, key="two", rest="paid", seen=seen)

    assert_answer(asked, 409, refused("has_balance", left="100.0000", currency="PEN"))
    assert seen == 1
    assert paid.status_code == 200, paid.json()
    assert [entry[0] for entry in entries(admin, item_id)] == ["principal", "repayment"]
    assert read(item_id)["state"] == "done"


def test_forgiving_a_balance_that_changed_is_refused(conn, user, admin, done):
    item_id = with_money(conn, user)
    ledger.record(conn, user, item_id, NOW, "repayment", Decimal(10), "test:part")

    response = done(item_id, rest="forgive", seen=1)

    assert_answer(response, 409, refused("balance_changed", left="90.0000", currency="PEN"))
    assert completions(admin, item_id) == []


def test_held_money_is_not_forgiven(conn, user, admin, done):
    item_id = with_money(conn, user, "held")

    response = done(item_id, rest="forgive", seen=1)

    assert_answer(response, 422, {"error": "invalid"})
    assert completions(admin, item_id) == []


@pytest.mark.parametrize("body", [{"rest": "paid"}, {"amount": "10"}, {"rest": "gift", "seen": 1}, {"seen": "1"}])
def test_a_body_that_does_not_fit_the_item_is_refused(conn, user, admin, done, body):
    item_id = with_money(conn, user)

    assert_answer(done(item_id, **body), 422, {"error": "invalid"})
    assert completions(admin, item_id) == []


def test_a_bill_asks_its_amount(conn, user, admin, done):
    item_id = bill(conn, user)

    assert_answer(done(item_id), 409, refused("needs_amount", usual_amount=None, currency="PEN"))
    assert entries(admin, item_id) == []


def test_a_bill_is_done_by_its_payment(conn, user, admin, done, read):
    item_id = bill(conn, user)

    response = done(item_id, amount="80.50", done_on=YESTERDAY.isoformat())

    [(completion_id, done_on)] = completions(admin, item_id)
    assert response.json()["completion_id"] == completion_id
    assert done_on == YESTERDAY
    assert entries(admin, item_id) == [("occurrence_payment", Decimal("80.5"), YESTERDAY)]
    assert read(item_id)["state"] == "open"


@pytest.mark.parametrize("body", [{"rest": "paid", "seen": 0}, {"seen": 0}])
def test_a_bill_has_no_rest(conn, user, admin, done, body):
    item_id = bill(conn, user)

    assert_answer(done(item_id, amount="80", **body), 422, {"error": "invalid"})
    assert entries(admin, item_id) == []


def test_a_repeating_item_is_not_done_twice_from_one_version(conn, user, admin, done, read):
    item_id = create(conn, user, due=TODAY)
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "month")
    version = read(item_id)["version"]

    first = done(item_id, version=version)
    second = done(item_id, key="two", version=version)

    assert first.status_code == 200, first.json()
    assert_answer(second, 409, {"error": "stale"})
    assert len(completions(admin, item_id)) == 1


@pytest.mark.parametrize("item_id", ["private", "unknown"])
def test_an_item_the_key_cannot_see_is_not_found(conn, user, admin, done, item_id):
    hidden = create(conn, user, is_private=True)
    target = hidden if item_id == "private" else uuid.uuid4()

    response = done(target, version=NOW.isoformat())

    assert_answer(response, 404, {"error": "not_found"})
    assert completions(admin, hidden) == []


def test_the_same_request_makes_one_completion(conn, user, admin, done, read):
    item_id = create(conn, user)
    version = read(item_id)["version"]

    first = done(item_id, version=version)
    again = done(item_id, version=version)

    assert_answer(again, 200, first.json())
    assert len(completions(admin, item_id)) == 1


def test_a_repeat_on_an_item_made_private_since_is_not_found(conn, user, admin, done, read):
    item_id = create(conn, user)
    version = read(item_id)["version"]
    done(item_id, version=version)
    admin.execute("UPDATE item SET is_private = true WHERE id = %s", [item_id])

    assert_answer(done(item_id, version=version), 404, {"error": "not_found"})


@pytest.mark.parametrize("kind", ["plain", "bill"])
def test_a_forgotten_request_does_not_run_again(conn, user, admin, done, read, kind):
    item_id = bill(conn, user) if kind == "bill" else create(conn, user)
    body = {"amount": "80"} if kind == "bill" else {}
    version = read(item_id)["version"]
    assert done(item_id, version=version, **body).status_code == 200
    admin.execute("DELETE FROM api_request")

    assert_answer(done(item_id, version=version, **body), 409, refused("key_reused"))
    assert len(completions(admin, item_id)) == 1


@pytest.mark.parametrize("body", [{"seen": 1}, {"amount": "1." + "0" * 17_000}])
def test_a_done_out_of_form_changes_nothing(conn, user, admin, done, body):
    item_id = bill(conn, user) if "amount" in body else create(conn, user)

    assert_answer(done(item_id, **body), 422, {"error": "invalid"})
    assert completions(admin, item_id) == []
