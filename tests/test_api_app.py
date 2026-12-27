"""spec-api.md sections 4 and 8: what a refused request is answered, and what the logs hold."""

import logging
import threading
import time
import uuid
from datetime import UTC, datetime

import httpx
import psycopg
import pytest
import uvicorn
from fastapi import Request
from psycopg.conninfo import make_conninfo
from pydantic import BaseModel

from api_client import get, request, settings
from brain import errors
from brain.api import database as api_database
from brain.api.app import create_app, server_config
from brain.clock import FixedClock
from conftest import PASSWORDS

SECRET = "s3cret-value"
CLOCK = FixedClock(datetime(2026, 1, 1, tzinfo=UTC))


class Body(BaseModel):
    number: int


def probe_app(connect, **changes):
    """The app with routes of the test: no route of its own takes a body yet."""
    app = create_app(connect, CLOCK, settings(**changes))

    @app.post("/probe/body")
    def body(sent: Body) -> Body:
        return sent

    @app.get("/probe/item/{item_id}")
    def item(item_id: uuid.UUID) -> None:
        return None

    @app.get("/probe/quoting")
    def quoting(request: Request) -> None:
        # The server's message quotes the value.
        api_database.run(request, lambda conn: conn.execute("SELECT %s::int", [SECRET]))

    @app.get("/probe/broken")
    def broken() -> None:
        raise RuntimeError(SECRET)

    return app


@pytest.fixture
def connect(database):
    dsn = make_conninfo(database, user="app", password=PASSWORDS["app"])
    return api_database.opener(settings(app_dsn=dsn, lock_timeout_seconds=2.5))


@pytest.fixture
def app(connect):
    return probe_app(connect)


@pytest.fixture
def logged(caplog):
    caplog.set_level(logging.DEBUG)

    def logged():
        # The test's own client logs the address it calls.
        records = [record for record in caplog.records if not record.name.startswith(("httpx", "httpcore"))]
        formatter = logging.Formatter()
        return "\n".join(formatter.format(record) for record in records)

    return logged


def assert_refused(response, status, code, logged):
    assert (response.status_code, response.json()) == (status, {"error": code})
    assert SECRET not in response.text + logged()
    assert "Traceback" not in logged()


def test_health_needs_no_key_and_says_only_that_it_is_up(app):
    response = get(app, "/health")

    assert (response.status_code, response.json()) == (200, {"status": "up"})


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_the_documentation_is_off_unless_asked_for(connect, path):
    assert get(probe_app(connect), path).status_code == 404
    assert get(probe_app(connect, docs=True), path).status_code == 200


@pytest.mark.parametrize(
    "content",
    [f'{{"number": "{SECRET}"}}', f'{{"{SECRET}": 1}}', f'{{"number": {SECRET}', b"\xff" + SECRET.encode()],
    ids=["wrong type", "missing field", "not JSON", "not text"],
)
def test_a_bad_body(app, logged, content):
    response = request(app, "POST", "/probe/body", content=content, headers={"content-type": "application/json"})

    assert_refused(response, 422, "invalid", logged)


def test_a_bad_id_in_a_path(app, logged):
    assert_refused(get(app, f"/probe/item/{SECRET}"), 422, "invalid", logged)


@pytest.mark.parametrize(
    "method, path", [("GET", f"/{SECRET}"), ("DELETE", "/health"), ("GET", "/health/"), (SECRET.upper(), "/health")]
)
def test_an_unknown_path_or_method(app, logged, method, path):
    response = request(app, method, path)

    assert_refused(response, 404, "not_found", logged)
    assert SECRET.upper() not in logged()


def chunks():
    async def send():
        for _ in range(4):
            yield SECRET.encode()

    return send()


@pytest.mark.parametrize("content", [SECRET * 4, None], ids=["declared", "in chunks"])
def test_a_body_above_the_limit(connect, logged, content):
    app = probe_app(connect, body_limit_bytes=30)

    response = request(app, "POST", "/probe/body", content=content or chunks())

    assert_refused(response, 413, "too_large", logged)


def test_a_body_at_the_limit_is_read(connect):
    content = b'{"number": 1}'
    app = probe_app(connect, body_limit_bytes=len(content))

    response = request(app, "POST", "/probe/body", content=content, headers={"content-type": "application/json"})

    assert response.json() == {"number": 1}


@pytest.mark.parametrize("path", ["/probe/quoting", "/probe/broken"])
def test_an_unexpected_error_tells_nothing(app, logged, path):
    response = get(app, path, params={"q": SECRET})

    # A value the database refuses is a `DataError`, which is no `ValueError`.
    assert_refused(response, 500, "internal", logged)


@pytest.mark.parametrize(
    "error, status, code",
    [
        (errors.NotFound(SECRET), 404, "not_found"),
        (errors.PrivateRefused(), 403, "forbidden"),
        (errors.Stale(), 409, "stale"),
        (errors.NotOpen("done"), 409, "refused"),
        (errors.HasBalance(1, "PEN"), 409, "refused"),
        (ValueError(SECRET), 422, "invalid"),
        (psycopg.errors.LockNotAvailable(SECRET), 503, "busy"),
        (psycopg.errors.QueryCanceled(SECRET), 503, "busy"),
    ],
)
def test_our_refusals(app, logged, error, status, code):
    @app.get("/probe/refused")
    def refused() -> None:
        raise error

    assert_refused(get(app, "/probe/refused"), status, code, logged)


@pytest.mark.parametrize("deadlocks, status", [(1, 200), (2, 503)])
def test_a_deadlock_is_tried_once_more(app, logged, deadlocks, status):
    tries = []

    def work(conn):
        tries.append(conn)
        if len(tries) <= deadlocks:
            raise psycopg.errors.DeadlockDetected(SECRET)
        return "done"

    @app.get("/probe/deadlock")
    def deadlock(request: Request) -> str:
        return api_database.run(request, work)

    response = get(app, "/probe/deadlock")

    assert response.status_code == status
    assert len(tries) == 2 and tries[0] is tries[1] and tries[0].closed
    assert SECRET not in response.text + logged()


def test_a_connection_has_the_waits_and_is_closed_after_the_request(app):
    seen = []

    @app.get("/probe/waits")
    def waits(request: Request) -> list:
        conn = api_database.connection(request)
        seen.append(conn)
        return [conn.execute(f"SHOW {name}").fetchone()[0] for name in ("lock_timeout", "statement_timeout")]

    assert get(app, "/probe/waits").json() == ["2500ms", "30s"]
    assert seen[0].closed


def test_no_connection_is_busy(logged):
    dsn = f"host=127.0.0.1 port=1 user=app password={SECRET} dbname=brain"
    app = probe_app(api_database.opener(settings(app_dsn=dsn, connect_timeout_seconds=2)))

    assert_refused(get(app, "/probe/quoting"), 503, "busy", logged)


@pytest.mark.parametrize("method", ["GET", "OPTIONS"])
def test_a_web_page_gets_no_leave_to_read(app, method):
    headers = {"origin": "https://example.com", "access-control-request-method": "GET"}

    response = request(app, method, "/health", headers=headers)

    assert not [name for name in response.headers if name.lower().startswith("access-control-")]


def test_a_request_writes_one_line_without_what_was_sent(app, logged):
    get(app, f"/probe/item/{uuid.UUID(int=7)}", params={"q": SECRET})

    lines = [line for line in logged().splitlines() if line.startswith("request ")]
    assert lines == ["request user=- key=- method=GET route=/probe/item/{item_id} status=200"]


def test_the_running_server_logs_neither_a_query_nor_a_traceback(app, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    handler = logging.StreamHandler()  # to the captured stderr, as the command's own logging
    logging.getLogger().addHandler(handler)
    server = uvicorn.Server(server_config(app, host="127.0.0.1", port=0))
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            assert time.monotonic() < deadline, "the server did not start"
            time.sleep(0.01)
        [listening] = server.servers
        base = f"http://127.0.0.1:{listening.sockets[0].getsockname()[1]}"
        with httpx.Client(base_url=base, trust_env=False) as client:
            assert client.get("/health", params={"q": SECRET}).status_code == 200
            assert client.get("/probe/broken", params={"q": SECRET}).status_code == 500
    finally:
        server.should_exit = True
        thread.join(10)
        logging.getLogger().removeHandler(handler)

    ours = [record for record in caplog.records if not record.name.startswith(("httpx", "httpcore"))]
    output = "".join(capsys.readouterr()) + "\n".join(logging.Formatter().format(record) for record in ours)
    server_lines = [line for line in output.splitlines() if "HTTP Request" not in line]
    assert any(record.name.startswith("uvicorn") for record in ours)
    assert not any(SECRET in line or "Traceback" in line for line in server_lines)
