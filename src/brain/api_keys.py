"""The keys of the API (spec-api.md section 2). Only a key's SHA-256 is stored.

The `_in` functions work inside the user's transaction. `create_in` needs a connection of `owner`.
"""

import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import NamedTuple

import psycopg

from brain.db.session import require_user
from brain.errors import NotFound
from brain.lists import clean_name

PREFIX = "brain_"
MAX_NAME = 40
_RANDOM_BYTES = 32
_KEY = re.compile(PREFIX + "[A-Za-z0-9_-]{43}")  # 43 base64url characters hold 32 bytes
_USE_STEP = timedelta(minutes=1)
_COLUMNS = "id, name, can_see_private, created_at, last_used_at"


@dataclass(frozen=True)
class ApiKey:
    id: uuid.UUID
    name: str = field(repr=False)  # what the user wrote stays out of logs
    can_see_private: bool
    created_at: datetime
    last_used_at: datetime | None


class Holder(NamedTuple):
    """Whose a key is, and what it may read."""

    user_id: uuid.UUID
    key_id: uuid.UUID
    see_private: bool


def new_key() -> str:
    return PREFIX + secrets.token_urlsafe(_RANDOM_BYTES)


def hash_of(key: str) -> bytes:
    return hashlib.sha256(key.encode()).digest()


def well_formed(key: str) -> bool:
    return _KEY.fullmatch(key) is not None


def _name(text: str) -> str:
    name = clean_name(text.strip(), MAX_NAME)
    if name.splitlines() != [name]:
        raise ValueError("a key's name is one line")
    return name


def create_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, name: str, can_see_private: bool) -> str:
    """A new key, given out this once. `ValueError` for a bad name or one a live key has."""
    require_user(conn, user_id)
    key = new_key()
    inserted = conn.execute(
        "INSERT INTO api_key (id, user_id, name, key_hash, can_see_private, created_at)"
        " VALUES (%s, %s, %s, %s, %s, %s)"
        " ON CONFLICT (user_id, name) WHERE revoked_at IS NULL DO NOTHING",
        [uuid.uuid4(), user_id, _name(name), hash_of(key), can_see_private, at],
    )
    if not inserted.rowcount:
        raise ValueError("that name is taken")
    return key


def list_in(conn: psycopg.Connection, user_id: uuid.UUID) -> list[ApiKey]:
    """The live keys, by name."""
    require_user(conn, user_id)
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM api_key WHERE user_id = %s AND revoked_at IS NULL ORDER BY name",  # noqa: S608 - a constant
        [user_id],
    ).fetchall()
    return [ApiKey(*row) for row in rows]


def find_in(conn: psycopg.Connection, user_id: uuid.UUID, name: str) -> ApiKey:
    """The live key with that name. `NotFound` if there is none."""
    require_user(conn, user_id)
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM api_key WHERE user_id = %s AND name = %s AND revoked_at IS NULL",  # noqa: S608 - a constant
        [user_id, _name(name)],
    ).fetchone()
    if row is None:
        raise NotFound
    return ApiKey(*row)


def revoke_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, key_id: uuid.UUID) -> None:
    require_user(conn, user_id)
    revoked = conn.execute(
        "UPDATE api_key SET revoked_at = %s WHERE user_id = %s AND id = %s AND revoked_at IS NULL",
        [at, user_id, key_id],
    )
    if not revoked.rowcount:
        raise NotFound


def resolve(conn: psycopg.Connection, key: str) -> Holder | None:
    """Whose live key this is, or None. Needs no user set."""
    if not well_formed(key):
        return None
    row = conn.execute("SELECT user_id, key_id, can_see_private FROM resolve_api_key(%s)", [hash_of(key)]).fetchone()
    return None if row is None else Holder(*row)


def touch_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, key_id: uuid.UUID) -> None:
    """Note that the key was used, at most once a minute."""
    require_user(conn, user_id)
    conn.execute(
        "UPDATE api_key SET last_used_at = %s"
        " WHERE user_id = %s AND id = %s AND (last_used_at IS NULL OR last_used_at < %s)",
        [at, user_id, key_id, at - _USE_STEP],
    )
