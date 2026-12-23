"""One function per table that writes a row for a user, as superuser. A new table adds its own here."""

from datetime import UTC, datetime

AT = datetime(2026, 1, 1, tzinfo=UTC)


def _app_user(conn, user_id):
    conn.execute("INSERT INTO app_user (id, display_name, created_at) VALUES (%s, 'Test', %s)", [user_id, AT])


def _user_identity(conn, user_id):
    conn.execute(
        "INSERT INTO user_identity (user_id, channel, external_id, linked_at) VALUES (%s, 'telegram', %s, %s)",
        [user_id, str(user_id), AT],
    )


def _user_setting(conn, user_id):
    conn.execute("INSERT INTO user_setting (user_id, key, value) VALUES (%s, 'test', '1')", [user_id])


# In dependency order.
SEEDS = {
    "app_user": _app_user,
    "user_identity": _user_identity,
    "user_setting": _user_setting,
}


def seed(conn, user_id):
    for write in SEEDS.values():
        write(conn, user_id)
