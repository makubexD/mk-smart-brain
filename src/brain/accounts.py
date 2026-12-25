"""Who a user is and which chat identities are theirs (spec-accounts.md)."""

import uuid
from zoneinfo import available_timezones

import psycopg

from brain.db.session import as_user, require_user
from brain.follow_up_store import changing_schedule


def resolve_identity(conn, channel, external_id):
    """The id of the active user behind a chat identity, or None. Needs no user set."""
    return conn.execute("SELECT resolve_identity(%s, %s)", [channel, external_id]).fetchone()[0]


def owner_id(conn: psycopg.Connection) -> uuid.UUID | None:
    """The id of the owner while active, or None. Needs no user set."""
    return conn.execute("SELECT owner_id()").fetchone()[0]


def unlink_identity(conn, user_id, channel):
    """Remove one channel. False if there is none to remove or it is the last one."""
    with as_user(conn, user_id):
        return conn.execute("SELECT unlink_identity(%s)", [channel]).fetchone()[0]


def set_timezone(conn, user_id, name, at):
    with as_user(conn, user_id):
        set_timezone_in(conn, user_id, name, at)


def set_timezone_in(conn, user_id, name, at):
    """Like `set_timezone`, inside a transaction already set to the user."""
    # The lower-case entries (localtime, posixrules) are whatever the server happens to be set to.
    # PostgreSQL reads CET, EET, MET and WET as fixed offsets, so its days would differ from Python's in summer.
    if name not in available_timezones() or not name[0].isupper() or name in ("Factory", "CET", "EET", "MET", "WET"):
        raise ValueError("unknown time zone")
    with changing_schedule(conn, user_id, at):
        conn.execute("UPDATE app_user SET timezone = %s WHERE id = %s", [name, user_id])


def set_display_name(conn, user_id, name):
    with as_user(conn, user_id):
        set_display_name_in(conn, user_id, name)


def set_display_name_in(conn, user_id, name):
    """Like `set_display_name`, inside a transaction already set to the user."""
    if not name.strip():
        raise ValueError("the name is empty")
    require_user(conn, user_id)
    conn.execute("UPDATE app_user SET display_name = %s WHERE id = %s", [name.strip(), user_id])
