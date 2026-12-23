"""Who a user is and which chat identities are theirs (spec-accounts.md)."""

from zoneinfo import available_timezones

from brain.db.session import as_user


def resolve_identity(conn, channel, external_id):
    """The id of the active user behind a chat identity, or None. Needs no user set."""
    return conn.execute("SELECT resolve_identity(%s, %s)", [channel, external_id]).fetchone()[0]


def unlink_identity(conn, user_id, channel):
    """Remove one channel. False if there is none to remove or it is the last one."""
    with as_user(conn, user_id):
        return conn.execute("SELECT unlink_identity(%s)", [channel]).fetchone()[0]


def set_timezone(conn, user_id, name):
    # The lower-case entries (localtime, posixrules) are whatever the server happens to be set to.
    if name not in available_timezones() or not name[0].isupper() or name == "Factory":
        raise ValueError("unknown time zone")
    with as_user(conn, user_id):
        conn.execute("UPDATE app_user SET timezone = %s WHERE id = %s", [name, user_id])


def set_display_name(conn, user_id, name):
    if not name.strip():
        raise ValueError("the name is empty")
    with as_user(conn, user_id):
        conn.execute("UPDATE app_user SET display_name = %s WHERE id = %s", [name.strip(), user_id])
