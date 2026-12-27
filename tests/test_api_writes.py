"""spec-api.md sections 4 and 5: what every write does around its operation, and what a refused one answers."""

import logging
import threading
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated

import psycopg
import pytest
from fastapi import Request
from psycopg.conninfo import make_conninfo

from api_client import request, settings
from brain import api_keys, api_requests, errors, states
from brain.api import auth, database, writes
from brain.api.app import create_app
from brain.clock import FixedClock
from brain.db.session import as_user
from conftest import PASSWORDS, USER_A, connect
from seed import AT, row_id

ITEM = row_id(USER_A, "item")
PATH = "/v1/probe"


class Probe(writes.Body):
    number: int
    day: writes.Day | None = None
    amount: writes.Amount | None = None


@pytest.fixture
def clock():
    return FixedClock(AT)


@pytest.fixture
def keys(seeded_database):
    """A key that sees private items and one that does not."""
    with connect(seeded_database, "owner") as conn, as_user(conn, USER_A):
        return {
            see_private: api_keys.create_in(conn, USER_A, AT, f"probe {see_private}", see_private)
            for see_private in (True, False)
        }


@pytest.fixture
def admin(seeded_database):
    with psycopg.connect(seeded_database, autocommit=True) as conn:
        yield conn


@pytest.fixture
def ran():
    return []


@pytest.fixture
def work(ran):
    """What the probe's operation does besides being counted: a test replaces its entry."""
    return {"then": lambda conn: None}


@pytest.fixture
def app(seeded_database, clock, ran, work):
    dsn = make_conninfo(seeded_database, user="app", password=PASSWORDS["app"])
    app = create_app(database.opener(settings(app_dsn=dsn)), clock, settings(app_dsn=dsn))
    router = auth.v1_router()

    def answer(request, who, sent, operation):
        def run(conn, at, value):
            ran.append(value)
            work["then"](conn)
            return operation(conn, at, value)

        return writes.once(request, who, sent, run, lambda conn, result: result)

    @router.post("/probe")
    def probe(request: Request, who: auth.Who, sent: Annotated[writes.Sent[Probe], writes.body(Probe)]):
        fields = sent.fields
        read = {"number": fields.number, "day": str(fields.day), "amount": str(fields.amount)}
        return answer(request, who, sent, lambda conn, at, value: read)

    @router.post("/probe/other")
    def other(request: Request, who: auth.Who, sent: Annotated[writes.Sent[Probe], writes.body(Probe)]):
        return answer(request, who, sent, lambda conn, at, value: {})

    @router.post("/probe/done")
    def done(request: Request, who: auth.Who, sent: Annotated[writes.Sent[Probe], writes.body(Probe)]):
        def complete(conn, at, value):
            states.done_in(conn, who.user_id, ITEM, api_requests.derived_key(who.key_id, value), at)
            return {}

        return answer(request, who, sent, complete)

    @router.post("/probe/version")
    def version(request: Request, who: auth.Who, sent: Annotated[writes.Sent, writes.body(writes.Versioned)]):
        return answer(request, who, sent, lambda conn, at, value: {"version": sent.fields.version.isoformat()})

    @router.post("/probe/empty")
    def empty(request: Request, who: auth.Who, sent: Annotated[writes.Sent, writes.body(writes.Body)]):
        return answer(request, who, sent, lambda conn, at, value: {})

    app.include_router(router)
    return app


@pytest.fixture
def post(app, keys):
    def post(sent='{"number": 1}', value="one", path=PATH, see_private=True, key=None):
        headers = {"authorization": f"Bearer {key or keys[see_private]}", "content-type": "application/json"}
        if value is not None:
            headers["idempotency-key"] = value
        return request(app, "POST", path, content=sent, headers=headers)

    return post


def assert_refused(response, reason, **fields):
    assert (response.status_code, response.json()) == (409, {"error": "refused", "reason": reason} | fields)


def assert_invalid(response, ran):
    assert (response.status_code, response.json()) == (422, {"error": "invalid"})
    assert ran == []


@pytest.mark.parametrize("value", [None, "", "a b", "x" * 145])
def test_a_missing_or_bad_idempotency_key_runs_nothing(post, ran, value):
    assert_invalid(post(value=value), ran)


def test_the_key_of_the_api_is_checked_before_the_body(post, ran):
    response = post("not JSON", value=None, key="brain_" + "x" * 43)

    assert (response.status_code, response.json()) == (401, {"error": "unauthorized"})
    assert ran == []


@pytest.mark.parametrize(
    "sent",
    [
        "not JSON",
        "",
        '{"number": "1"}',
        '{"number": true}',
        '{"number": 1, "more": 2}',
        '{"number": 1, "day": 20260101}',
        '{"number": 1, "day": "20260101"}',
        '{"number": 1, "day": "1899-12-31"}',
        '{"number": 1, "day": "9000-12-32"}',
        '{"number": 1, "day": "9001-01-01"}',
        '{"number": 1, "amount": "abc"}',
        '{"number": 1, "amount": "NaN"}',
        '{"number": 1, "amount": "1_000"}',
        '{"number": 1, "amount": 10.5}',
    ],
)
def test_a_body_out_of_form_runs_nothing(post, ran, sent):
    assert_invalid(post(sent), ran)


@pytest.mark.parametrize("day", [writes.FIRST_DAY, writes.LAST_DAY])
def test_the_days_and_an_amount_in_form_are_typed(post, day):
    response = post(f'{{"number": 1, "day": "{day.isoformat()}", "amount": "10.50"}}')

    assert response.json() == {"number": 1, "day": str(day), "amount": str(Decimal("10.50"))}
    assert (date(1900, 1, 1), date(9000, 12, 31)) == (writes.FIRST_DAY, writes.LAST_DAY)


@pytest.mark.parametrize("version", ['"2026-01-01T00:00:00"', '"2026-01-01"', "0", "null"])
def test_a_version_without_an_offset_is_refused(post, ran, version):
    assert_invalid(post(f'{{"version": {version}}}', path=f"{PATH}/version"), ran)


def test_a_version_is_read_as_it_was_given(post):
    response = post('{"version": "2026-01-01T00:00:00.000001+00:00"}', path=f"{PATH}/version")

    assert response.json() == {"version": "2026-01-01T00:00:00.000001+00:00"}


def test_the_same_request_runs_once(post, ran):
    first = post('{"number": 1, "amount": "2"}')
    again = post('{ "amount": "2", "number": 1 }')

    assert (again.status_code, again.json()) == (first.status_code, first.json())
    assert first.status_code == 200
    assert ran == ["one"]


def test_an_empty_body_is_an_empty_object(post, ran):
    path = f"{PATH}/empty"

    statuses = [post(sent, path=path).status_code for sent in ("", "", "{}")]

    assert statuses == [200, 200, 200]
    assert ran == ["one"]


def test_an_empty_body_still_needs_the_fields(post, ran):
    assert_invalid(post(""), ran)


@pytest.mark.parametrize("change", [{"sent": '{"number": 2}'}, {"path": f"{PATH}/other"}])
def test_a_key_of_another_request_is_refused(post, ran, change):
    post()

    assert_refused(post(**change), "key_reused")
    assert ran == ["one"]


def test_each_key_of_the_api_has_its_own_values(post, ran):
    post()

    assert post(see_private=False).status_code == 200
    assert ran == ["one", "one"]


def test_a_forgotten_request_does_not_run_again(post, ran, clock):
    path = f"{PATH}/done"
    assert post(path=path).status_code == 200
    clock.advance(timedelta(days=31))
    assert post(value="two").status_code == 200  # the write that forgets the first

    assert_refused(post(path=path), "key_reused")
    assert ran == ["one", "two"]


def test_work_that_raises_stores_nothing(post, ran, work, admin):
    def fail(conn):
        conn.execute("INSERT INTO category (id, user_id, name) VALUES (%s, %s, 'Nueva')", [uuid.uuid4(), USER_A])
        raise errors.AlreadyDone

    work["then"] = fail
    assert_refused(post(), "already_done")
    work["then"] = lambda conn: None

    assert post().status_code == 200
    assert ran == ["one", "one"]
    assert admin.execute("SELECT count(*) FROM category WHERE name = 'Nueva'").fetchone() == (0,)


def test_two_requests_at_once_with_one_key_run_once(post, ran, work):
    inside, let_go = threading.Event(), threading.Event()

    def hold(conn):
        inside.set()
        assert let_go.wait(10)

    work["then"] = hold
    responses = []
    threads = [threading.Thread(target=lambda: responses.append(post())) for _ in range(2)]
    threads[0].start()
    assert inside.wait(10)
    threads[1].start()
    threads[1].join(0.5)
    waited = threads[1].is_alive()
    let_go.set()
    for thread in threads:
        thread.join(10)

    assert waited
    assert [response.status_code for response in responses] == [200, 200]
    assert ran == ["one"]


@pytest.mark.parametrize(
    "error, reason, fields",
    [
        (errors.NotOpen("done"), "not_open", {"state": "done"}),
        (errors.AlreadyDone(), "already_done", {}),
        (errors.NeedsAmount(Decimal("80.00"), "PEN"), "needs_amount", {"usual_amount": "80.00", "currency": "PEN"}),
        (errors.NeedsAmount(None, None), "needs_amount", {"usual_amount": None, "currency": None}),
        (errors.HasBalance(Decimal("10"), "PEN"), "has_balance", {"left": "10", "currency": "PEN"}),
        (errors.BalanceChanged(Decimal("10"), "PEN"), "balance_changed", {"left": "10", "currency": "PEN"}),
        (errors.AboveBalance(Decimal("10"), "PEN"), "above_balance", {"left": "10", "currency": "PEN"}),
        (errors.SeveralPeople([uuid.UUID(int=1)]), "several_people", {"people": [str(uuid.UUID(int=1))]}),
        (errors.HeldOpen(ITEM), "held_open", {"item_id": str(ITEM)}),
        (
            errors.NeedsConfirmation((date(2026, 1, 2), date(2026, 1, 3))),
            "needs_confirmation",
            {"due": {"first": "2026-01-02", "last": "2026-01-03"}},
        ),
        (errors.AlreadyReversed(), "already_reversed", {}),
        (errors.NotReversible(), "not_reversible", {}),
        (errors.Refused("not_offered"), "not_offered", {}),
    ],
)
def test_each_refusal_says_why(post, work, error, reason, fields):
    def fail(conn):
        raise error

    work["then"] = fail

    assert_refused(post(), reason, **fields)


@pytest.mark.parametrize("see_private", [True, False])
def test_a_private_held_item_is_named_only_to_a_key_that_sees_it(post, work, admin, see_private):
    admin.execute("UPDATE item SET is_private = true WHERE id = %s", [ITEM])

    def fail(conn):
        raise errors.HeldOpen(ITEM)

    work["then"] = fail

    assert_refused(post(see_private=see_private), "held_open", item_id=str(ITEM) if see_private else None)


def test_the_idempotency_key_is_in_no_log(post, caplog):
    caplog.set_level(logging.DEBUG)
    value = "s3cret-value"

    post(value=value)
    post('{"number": 2}', value=value)

    records = [record for record in caplog.records if not record.name.startswith(("httpx", "httpcore"))]
    assert records
    assert not any(value in logging.Formatter().format(record) for record in records)
