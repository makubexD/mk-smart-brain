"""Who a request is: the user of its bearer key and nothing the request says (spec-api.md section 4)."""

from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, Request
from starlette.exceptions import HTTPException

from brain import api_keys
from brain.api import database
from brain.db.session import as_user

Caller = api_keys.Holder


def caller(request: Request) -> Caller:
    """The holder of the request's key, else 401 with no word of why."""
    scheme, _, key = request.headers.get("authorization", "").partition(" ")
    # Checked before the connection, so that a malformed key costs none.
    if scheme.lower() != "bearer" or not api_keys.well_formed(key):
        raise HTTPException(401)
    at = request.app.state.clock.now()

    def use(conn: psycopg.Connection) -> Caller | None:
        holder = api_keys.resolve(conn, key)
        if holder:
            # A transaction of its own: the use is written whatever the request goes on to do.
            with as_user(conn, holder.user_id):
                api_keys.touch_in(conn, holder.user_id, at, holder.key_id)
        return holder

    holder = database.run(request, use)
    if holder is None:
        raise HTTPException(401)
    request.state.user_id, request.state.key_id = holder.user_id, holder.key_id
    return holder


# What a route takes to know its caller.
Who = Annotated[Caller, Depends(caller)]


def v1_router() -> APIRouter:
    """The router of the `/v1` routes: each of them needs a key."""
    return APIRouter(prefix="/v1", dependencies=[Depends(caller)])
