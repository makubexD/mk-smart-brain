"""One function per table that writes a row for a user, as superuser. A new table adds its own here."""

import hashlib
import uuid
from datetime import UTC, date, datetime, time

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


def row_id(user_id, name):
    """The id of a user's seeded row: fixed, and different for each user."""
    return uuid.uuid5(user_id, name)


def _category(conn, user_id):
    conn.execute(
        "INSERT INTO category (id, user_id, name) VALUES (%s, %s, 'Casa')", [row_id(user_id, "category"), user_id]
    )


def _project(conn, user_id):
    conn.execute(
        "INSERT INTO project (id, user_id, name) VALUES (%s, %s, 'Obra')", [row_id(user_id, "project"), user_id]
    )


def _person(conn, user_id):
    conn.execute("INSERT INTO person (id, user_id, name) VALUES (%s, %s, 'Ana')", [row_id(user_id, "person"), user_id])


def _item(conn, user_id):
    # Two, for the link between them.
    for name in ("item", "other item"):
        conn.execute(
            "INSERT INTO item (id, user_id, title, category_id, created_at, updated_at)"
            " VALUES (%s, %s, 'Pagar', %s, %s, %s)",
            [row_id(user_id, name), user_id, row_id(user_id, "category"), AT, AT],
        )


def _item_date(conn, user_id):
    conn.execute(
        "INSERT INTO item_date (id, user_id, item_id, role, first_day, last_day) VALUES (%s, %s, %s, 'due', %s, %s)",
        [row_id(user_id, "item_date"), user_id, row_id(user_id, "item"), date(2026, 1, 2), date(2026, 1, 2)],
    )


def _item_person(conn, user_id):
    conn.execute(
        "INSERT INTO item_person (id, user_id, item_id, person_id, role) VALUES (%s, %s, %s, %s, 'with')",
        [row_id(user_id, "item_person"), user_id, row_id(user_id, "item"), row_id(user_id, "person")],
    )


def _item_link(conn, user_id):
    item_a, item_b = sorted([row_id(user_id, "item"), row_id(user_id, "other item")])
    conn.execute(
        "INSERT INTO item_link (id, user_id, item_a, item_b) VALUES (%s, %s, %s, %s)",
        [row_id(user_id, "item_link"), user_id, item_a, item_b],
    )


def _completion(conn, user_id):
    conn.execute(
        "INSERT INTO completion (id, user_id, item_id, done_on, request_key, recorded_at)"
        " VALUES (%s, %s, %s, %s, 'test', %s)",
        [row_id(user_id, "completion"), user_id, row_id(user_id, "item"), date(2026, 1, 1), AT],
    )


def _money(conn, user_id):
    # An advance never closes by itself, so the state tests can still complete the item.
    conn.execute(
        "INSERT INTO money (id, user_id, item_id, direction, currency) VALUES (%s, %s, %s, 'advance', 'PEN')",
        [row_id(user_id, "money"), user_id, row_id(user_id, "item")],
    )


def _ledger_entry(conn, user_id):
    conn.execute(
        "INSERT INTO ledger_entry (id, user_id, item_id, entry_type, amount, currency, occurred_on, recorded_at,"
        " request_key) VALUES (%s, %s, %s, 'principal', 100, 'PEN', %s, %s, 'test')",
        [row_id(user_id, "ledger_entry"), user_id, row_id(user_id, "item"), date(2026, 1, 1), AT],
    )


# The availability rows are of the year 2000, so they change no result.
def _week_block(conn, user_id):
    conn.execute(
        "INSERT INTO week_block (id, user_id, kind, weekdays, starts, ends) VALUES (%s, %s, 'sleep', '{1}', %s, %s)",
        [row_id(user_id, "week_block"), user_id, time(22), time(9)],
    )


def _day_change(conn, user_id):
    conn.execute(
        "INSERT INTO day_change (id, user_id, first_day, last_day, kind, created_at)"
        " VALUES (%s, %s, %s, %s, 'off', %s)",
        [row_id(user_id, "day_change"), user_id, date(2000, 1, 3), date(2000, 1, 3), AT],
    )


def _trip(conn, user_id):
    conn.execute(
        "INSERT INTO trip (id, user_id, first_day, last_day) VALUES (%s, %s, %s, %s)",
        [row_id(user_id, "trip"), user_id, date(2000, 1, 3), date(2000, 1, 4)],
    )


def _item_availability(conn, user_id):
    conn.execute(
        "INSERT INTO item_availability (id, user_id, item_id) VALUES (%s, %s, %s)",
        [row_id(user_id, "item_availability"), user_id, row_id(user_id, "item")],
    )


def _follow_up(conn, user_id):
    conn.execute(
        "INSERT INTO follow_up (id, user_id, item_id, created_at) VALUES (%s, %s, %s, %s)",
        [row_id(user_id, "follow_up"), user_id, row_id(user_id, "item"), AT],
    )


def _follow_up_attempt(conn, user_id):
    conn.execute(
        "INSERT INTO follow_up_attempt (id, user_id, follow_up_id, scheduled_for, kind, fired_at)"
        " VALUES (%s, %s, %s, %s, 'reminder', %s)",
        [row_id(user_id, "follow_up_attempt"), user_id, row_id(user_id, "follow_up"), AT, AT],
    )


def _daily_check(conn, user_id):
    conn.execute(
        "INSERT INTO daily_check (id, user_id, day) VALUES (%s, %s, %s)",
        [row_id(user_id, "daily_check"), user_id, date(2000, 1, 3)],
    )


def _sent_message(conn, user_id):
    conn.execute(
        "INSERT INTO sent_message (id, user_id, channel, provider_message_id, sent_at)"
        " VALUES (%s, %s, 'telegram', '1', %s)",
        [row_id(user_id, "sent_message"), user_id, AT],
    )


# Already sent, so it is nothing to send or to count in a test of its own.
def _outbox(conn, user_id):
    conn.execute(
        "INSERT INTO outbox (id, user_id, attempt_id, item_id, kind, scheduled_for, status, message_id)"
        " VALUES (%s, %s, %s, %s, 'reminder', %s, 'sent', %s)",
        [
            row_id(user_id, "outbox"),
            user_id,
            row_id(user_id, "follow_up_attempt"),
            row_id(user_id, "item"),
            AT,
            row_id(user_id, "sent_message"),
        ],
    )


def _capture_part(conn, user_id):
    conn.execute(
        "INSERT INTO capture_part (id, user_id, source_key, item_id, ordinal, kind, value, spans, status, created_at)"
        " VALUES (%s, %s, 'test', %s, 0, 'urgent', '{}', '[]', 'applied', %s)",
        [row_id(user_id, "capture_part"), user_id, row_id(user_id, "item"), AT],
    )


def _bot_prompt(conn, user_id):
    conn.execute(
        "INSERT INTO bot_prompt (id, user_id, provider_message_id, kind, item_id, created_at)"
        " VALUES (%s, %s, '2', 'title', %s, %s)",
        [row_id(user_id, "bot_prompt"), user_id, row_id(user_id, "item"), AT],
    )


def _api_key(conn, user_id):
    conn.execute(
        "INSERT INTO api_key (id, user_id, name, key_hash, can_see_private, created_at)"
        " VALUES (%s, %s, 'casa', %s, false, %s)",
        [row_id(user_id, "api_key"), user_id, hashlib.sha256(user_id.bytes).digest(), AT],
    )


def _api_request(conn, user_id):
    conn.execute(
        "INSERT INTO api_request (user_id, key_id, idempotency_key, request_hash, status, result, created_at)"
        " VALUES (%s, %s, 'test', '', 200, '{}', %s)",
        [user_id, row_id(user_id, "api_key"), AT],
    )


# In dependency order.
SEEDS = {
    "app_user": _app_user,
    "user_identity": _user_identity,
    "user_setting": _user_setting,
    "category": _category,
    "project": _project,
    "person": _person,
    "item": _item,
    "item_date": _item_date,
    "item_person": _item_person,
    "item_link": _item_link,
    "completion": _completion,
    "money": _money,
    "ledger_entry": _ledger_entry,
    "week_block": _week_block,
    "day_change": _day_change,
    "trip": _trip,
    "item_availability": _item_availability,
    "follow_up": _follow_up,
    "follow_up_attempt": _follow_up_attempt,
    "daily_check": _daily_check,
    "sent_message": _sent_message,
    "outbox": _outbox,
    "capture_part": _capture_part,
    "bot_prompt": _bot_prompt,
    "api_key": _api_key,
    "api_request": _api_request,
}


def seed(conn, user_id):
    for write in SEEDS.values():
        write(conn, user_id)
