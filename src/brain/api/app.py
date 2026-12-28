"""The HTTP application (spec-api.md sections 3, 4 and 8).

An answer to a refused request is `{"error": <code>}` and nothing else, except that a `refused` one also says its
`reason` and that reason's fields. No log holds what was sent: a request's one line has ids, the method, the route's
pattern and the status. No cross-origin header is ever sent, so that a web page cannot use the API.
"""

import logging
import threading
from collections.abc import Callable
from typing import Any

import psycopg
import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from brain import errors
from brain.api import actions, capture, edit, items, lists, money, preferences, shapes, trips, week
from brain.api.database import Busy
from brain.api.settings import ApiSettings
from brain.clock import Clock

PORT = 8765
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
# The codes of the statuses raised as an `HTTPException`. The framework answers 400 for a body it cannot parse, and
# 405 for a method a path does not take.
_STATUSES = {400: (422, "invalid"), 401: (401, "unauthorized"), 403: (403, "forbidden"), 405: (404, "not_found")}
_CODES = {404: "not_found", 409: "refused", 413: "too_large", 422: "invalid", 503: "busy"}
# Refusals that our own fault can cause too, so their type is logged.
_LOGGED = (ValueError, Busy, psycopg.OperationalError)
# A class is matched before its bases.
_REFUSALS = {
    errors.NotFound: (404, "not_found"),
    errors.PrivateRefused: (403, "forbidden"),
    errors.Stale: (409, "stale"),
    errors.NotOpen: (409, "refused"),
    errors.AlreadyDone: (409, "refused"),
    errors.AlreadyReversed: (409, "refused"),
    errors.NotReversible: (409, "refused"),
    errors.NeedsAmount: (409, "refused"),
    errors.NeedsConfirmation: (409, "refused"),
    errors.HasBalance: (409, "refused"),
    errors.AboveBalance: (409, "refused"),
    errors.HeldOpen: (409, "refused"),
    errors.SeveralPeople: (409, "refused"),
    errors.Refused: (409, "refused"),
    ValueError: (422, "invalid"),
    Busy: (503, "busy"),
    # No connection, a lock or a statement that waited too long, a deadlock outside `database.run`.
    psycopg.OperationalError: (503, "busy"),
}


def _balance(reason: str) -> Callable[[errors.HasBalance | errors.AboveBalance], dict[str, Any]]:
    return lambda error: {"reason": reason, "left": shapes.amount(error.left), "currency": error.currency}


def _due(error: errors.NeedsConfirmation) -> dict[str, Any]:
    first, last = error.due
    return {"reason": "needs_confirmation", "due": {"first": first.isoformat(), "last": last.isoformat()}}


# What a 409 `refused` says besides its code. A class is matched before its bases.
_REASONS: dict[type[Exception], Callable[[Any], dict[str, Any]]] = {
    errors.NotOpen: lambda error: {"reason": "not_open", "state": error.state},
    errors.AlreadyDone: lambda _: {"reason": "already_done"},
    errors.AlreadyReversed: lambda _: {"reason": "already_reversed"},
    errors.NotReversible: lambda _: {"reason": "not_reversible"},
    errors.NeedsAmount: lambda error: {
        "reason": "needs_amount",
        "usual_amount": shapes.amount(error.usual),
        "currency": error.currency,
    },
    errors.NeedsConfirmation: _due,
    errors.BalanceChanged: _balance("balance_changed"),
    errors.HasBalance: _balance("has_balance"),
    errors.AboveBalance: _balance("above_balance"),
    errors.SeveralPeople: lambda error: {"reason": "several_people", "people": [str(each) for each in error.people]},
    errors.HeldOpen: lambda error: {
        "reason": "held_open",
        "item_id": None if error.item_id is None else str(error.item_id),
    },
    errors.Refused: lambda error: {"reason": error.reason},
}

log = logging.getLogger(__name__)


def create_app(connect: Callable[[], psycopg.Connection], clock: Clock, settings: ApiSettings) -> FastAPI:
    """The application. `connect` opens the connection a request works on."""
    app = FastAPI(
        title="brain",
        docs_url="/docs" if settings.docs else None,
        redoc_url="/redoc" if settings.docs else None,
        openapi_url="/openapi.json" if settings.docs else None,
        redirect_slashes=False,
    )
    app.state.connect, app.state.clock, app.state.settings = connect, clock, settings
    app.state.slots = threading.BoundedSemaphore(settings.max_connections)
    for kind, (status, code) in _REFUSALS.items():
        app.add_exception_handler(kind, _handler(status, code, logged=kind in _LOGGED))
    app.add_exception_handler(RequestValidationError, _handler(422, "invalid"))
    app.add_exception_handler(HTTPException, _refused_by_status)
    app.add_middleware(_Guard, body_limit=settings.body_limit_bytes, slots=app.state.slots)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "up"}

    for module in (items, money, lists, actions, capture, edit, preferences, week, trips):
        app.include_router(module.router())
    return app


def server_config(app: FastAPI, host: str = "0.0.0.0", port: int = PORT) -> uvicorn.Config:  # noqa: S104
    """How the server runs. All addresses inside the container: Compose says which one is published."""
    return uvicorn.Config(
        app,
        host=host,
        port=port,
        # The access log has the path and the query string.
        access_log=False,
        # The loggers stay as the process set them up.
        log_config=None,
        lifespan="off",
        ws="none",
        proxy_headers=False,
        server_header=False,
    )


def _error(status: int, code: str, why: dict[str, Any] | None = None) -> JSONResponse:
    return JSONResponse({"error": code} | (why or {}), status)


def _why(error: Exception) -> dict[str, Any] | None:
    reason = next((_REASONS[kind] for kind in type(error).__mro__ if kind in _REASONS), None)
    return None if reason is None else reason(error)


def _handler(status: int, code: str, *, logged: bool = False) -> Callable[[Request, Exception], JSONResponse]:
    def answer(request: Request, error: Exception) -> JSONResponse:
        if logged:
            # The type and the code only, as for an unexpected error; the text of `Busy` is ours.
            reason = str(error) if isinstance(error, Busy) else getattr(error, "sqlstate", None)
            log.warning("request refused, error=%s reason=%s", type(error).__name__, reason)
        return _error(status, code, _why(error))

    return answer


def _refused_by_status(request: Request, error: HTTPException) -> JSONResponse:
    status = error.status_code
    return _error(*_STATUSES.get(status, (status, _CODES.get(status, "error"))))


class _Disconnected(Exception):
    """The client went away before its whole body arrived."""


class _Guard:
    """Around everything but the framework's last resort, which would raise again and so log a traceback.

    It refuses a large body before it is read, closes the request's connection, and writes the request's line.
    """

    def __init__(self, app: ASGIApp, body_limit: int, slots: threading.BoundedSemaphore) -> None:
        self.app, self.body_limit, self.slots = app, body_limit, slots

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        state = scope.setdefault("state", {})
        status = 0

        async def noting(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            body = await self._body(scope, receive)
            if body is None:
                await _error(413, "too_large")(scope, receive, noting)
            else:
                await self.app(scope, _replaying(body, receive), noting)
        except _Disconnected:
            # A truncated body is never run as if it were the whole of it.
            pass
        except Exception as error:
            # The type and the code only: a message may quote what was sent or what is stored.
            log.error("request failed, error=%s code=%s", type(error).__name__, getattr(error, "sqlstate", None))
            if not status:
                await _error(500, "internal")(scope, receive, noting)
        finally:
            if conn := state.pop("conn", None):
                conn.close()
                self.slots.release()
            route = scope.get("route")
            log.info(
                "request user=%s key=%s method=%s route=%s status=%d",
                state.get("user_id", "-"),
                state.get("key_id", "-"),
                scope["method"] if scope["method"] in _METHODS else "-",
                getattr(route, "path", "-"),
                status,
            )

    async def _body(self, scope: Scope, receive: Receive) -> bytes | None:
        """The whole body, or None for one above the limit."""
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > self.body_limit:
            return None
        # A body in chunks declares no length, so it is counted as it comes.
        body = bytearray()
        more = True
        while more:
            message = await receive()
            if message["type"] != "http.request":
                raise _Disconnected
            body += message.get("body", b"")
            if len(body) > self.body_limit:
                return None
            more = message.get("more_body", False)
        return bytes(body)


def _replaying(body: bytes, receive: Receive) -> Receive:
    """A `receive` that gives `body` once, then what comes after it."""
    given = False

    async def again() -> Message:
        nonlocal given
        if given:
            return await receive()
        given = True
        return {"type": "http.request", "body": body, "more_body": False}

    return again
