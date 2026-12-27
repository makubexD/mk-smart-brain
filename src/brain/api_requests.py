"""The writes of the API that already ran (spec-api.md sections 2 and 4), so that a repeat changes nothing.

The functions work inside the user's transaction.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from brain import items
from brain.db.session import require_user
from brain.lists import MAX_NAME

CHANNEL = "api"
_UUID_LENGTH = 36
# What is left of a stored key after the longest text put around a value: `ledger:rest:api:<key id>:<value>` before it,
# and `:up` after it.
MAX_KEY = MAX_NAME - len(f"ledger:rest:{CHANNEL}:") - _UUID_LENGTH - len(":") - len(":up")
_VALUE = re.compile(f"[!-~]{{1,{MAX_KEY}}}")  # visible ASCII


@dataclass(frozen=True)
class Stored:
    """What a request left behind."""

    request_hash: bytes
    status: int
    result: dict[str, Any]


def well_formed(value: str) -> bool:
    return _VALUE.fullmatch(value) is not None


def derived_key(key_id: uuid.UUID, value: str) -> str:
    """The key of whatever a request with this `Idempotency-Key` makes."""
    return f"{CHANNEL}:{key_id}:{value}"


def message_id(key_id: uuid.UUID, value: str) -> str:
    """The id of the message a captured text is, which its source keys hold."""
    return f"{key_id}:{value}"


def lock_in(conn: psycopg.Connection, user_id: uuid.UUID, key_id: uuid.UUID, value: str) -> None:
    """Hold off another request with the same value until this transaction ends. Take it before any other lock."""
    require_user(conn, user_id)
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"request:{key_id}:{value}"])


def find_in(conn: psycopg.Connection, user_id: uuid.UUID, key_id: uuid.UUID, value: str) -> Stored | None:
    require_user(conn, user_id)
    row = conn.execute(
        "SELECT request_hash, status, result FROM api_request"
        " WHERE user_id = %s AND key_id = %s AND idempotency_key = %s",
        [user_id, key_id, value],
    ).fetchone()
    return None if row is None else Stored(*row)


def add_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    key_id: uuid.UUID,
    value: str,
    request_hash: bytes,
    status: int,
    result: dict[str, Any],
    at: datetime,
) -> None:
    require_user(conn, user_id)
    conn.execute(
        "INSERT INTO api_request (user_id, key_id, idempotency_key, request_hash, status, result, created_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s)",
        [user_id, key_id, value, request_hash, status, Jsonb(result), at],
    )


def prune_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, days: int) -> None:
    """Forget the requests made more than `days` ago."""
    require_user(conn, user_id)
    conn.execute("DELETE FROM api_request WHERE user_id = %s AND created_at < %s", [user_id, at - timedelta(days=days)])


def used_in(conn: psycopg.Connection, user_id: uuid.UUID, key_id: uuid.UUID, value: str) -> bool:
    """Whether something was already made with this value, its request remembered or not."""
    require_user(conn, user_id)
    key = derived_key(key_id, value)
    # What `capture` makes from the first position of a message.
    source_key = items.source_key(CHANNEL, message_id(key_id, value), 0)
    row = conn.execute(
        "SELECT EXISTS (SELECT FROM completion WHERE user_id = %(user)s AND request_key = ANY(%(completion)s))"
        " OR EXISTS (SELECT FROM ledger_entry WHERE user_id = %(user)s AND request_key = ANY(%(entry)s))"
        " OR EXISTS (SELECT FROM item WHERE user_id = %(user)s AND source_key = %(source)s)"
        " OR EXISTS (SELECT FROM capture_part WHERE user_id = %(user)s AND source_key = %(source)s)",
        {
            "user": user_id,
            "completion": [key, f"ledger:rest:{key}"],
            "entry": [key, f"rest:{key}", f"{key}:up"],
            "source": source_key,
        },
    ).fetchone()
    return row[0]
