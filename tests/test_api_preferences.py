"""spec-api.md section 6: the settings the bot shows, and the time zone."""

import subprocess
import sys
import uuid
from datetime import timedelta
from itertools import count

import pytest

from api_client import get, request
from brain import accounts, backup_schedule, follow_up, items, settings, shown_settings
from brain.db.session import as_user
from conftest import USER_B
from seed import SEEDS
from test_api_done import assert_answer
from test_api_lists import MISSING, app, call, make_key  # noqa: F401  fixtures
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures


def shown(response) -> dict[str, dict]:
    assert response.status_code == 200, response.json()
    return {each["key"]: each for each in response.json()["settings"]}


def test_every_setting_the_bot_shows_is_answered(call) -> None:
    response = call("settings")

    answered = shown(response)
    assert list(answered) == list(shown_settings.SETTING_KEYS)
    assert response.json()["timezone"] == "America/Lima"
    assert answered["default_currency"] == {"key": "default_currency", "kind": "str", "value": "PEN", "default": "PEN"}
    assert not {backup_schedule.FREQUENCY_KEY, backup_schedule.TIME_KEY} & set(answered)


def test_the_application_declares_every_key_by_itself() -> None:
    # A fresh interpreter: here, other tests have imported the modules that declare.
    program = (
        "import sys, brain.api.app\n"
        "from brain import settings\n"
        "declared = {each.key for each in settings.registry.settings()}\n"
        "print(sorted(set(sys.modules['brain.shown_settings'].SETTING_KEYS) - declared))\n"
    )

    ran = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True, check=True)  # noqa: S603  a program written here

    assert ran.stdout == "[]\n"


def test_a_changed_setting_shows_its_value_and_its_default(call, conn, user) -> None:
    settings.registry.set_value(conn, user, "snooze_limit", 5, NOW)

    limit = shown(call("settings"))["snooze_limit"]

    assert (limit["value"], limit["default"]) == (5, 3)


def test_another_users_changes_do_not_show(call, conn, admin, user) -> None:
    SEEDS["app_user"](admin, USER_B)
    with as_user(conn, USER_B):
        settings.registry.set_value_in(conn, USER_B, "snooze_limit", 9, NOW)

    assert shown(call("settings"))["snooze_limit"]["value"] == 3


def test_settings_need_a_key(app) -> None:
    assert get(app, "/v1/settings").status_code == 401


@pytest.fixture
def write(app, make_key, user):
    """One write of the user, with an `Idempotency-Key` of its own."""
    authorization = {"authorization": f"Bearer {make_key(user)}"}
    numbers = count()

    def write(method, path, body=None, key=None):
        headers = authorization | {"idempotency-key": key or f"write-{next(numbers)}"}
        return request(app, method, f"/v1/{path}", json=body, headers=headers)

    return write


def changes(admin, user):
    return admin.execute("SELECT key, value FROM user_setting WHERE user_id = %s ORDER BY key", [user]).fetchall()


@pytest.mark.parametrize(
    "key, value",
    [("snooze_limit", 5), ("morning_check", False), ("default_currency", "USD")],
    ids=["int", "bool", "str"],
)
def test_a_setting_is_stored_and_answered(write, admin, user, key, value) -> None:
    response = write("PUT", f"settings/{key}", {"value": value})

    assert response.status_code == 200, response.json()
    assert (response.json()["key"], response.json()["value"]) == (key, value)
    assert changes(admin, user) == [(key, value)]


@pytest.mark.parametrize(
    "key, body",
    [
        ("snooze_limit", {"value": "5"}),
        ("snooze_limit", {"value": True}),
        ("snooze_limit", {"value": 5.0}),
        ("snooze_limit", {"value": None}),
        ("morning_check", {"value": 0}),
        ("list_page_size", {"value": 21}),
        ("default_currency", {"value": "usd"}),
        ("snooze_limit", {}),
    ],
    ids=["text", "bool for int", "float", "null", "int for bool", "out of range", "lowercase", "no value"],
)
def test_a_value_that_cannot_be_stored_is_refused(write, admin, user, key, body) -> None:
    assert_answer(write("PUT", f"settings/{key}", body), 422, {"error": "invalid"})

    assert changes(admin, user) == []


@pytest.mark.parametrize("key", ["nothing", backup_schedule.FREQUENCY_KEY])
@pytest.mark.parametrize("method, body", [("PUT", {"value": "daily"}), ("DELETE", None)], ids=["put", "delete"])
def test_a_key_the_bot_does_not_show_is_not_found(write, admin, user, key, method, body) -> None:
    assert_answer(write(method, f"settings/{key}", body), 404, MISSING)

    assert changes(admin, user) == []


def test_a_removed_change_answers_the_default(write, admin, user) -> None:
    write("PUT", "settings/snooze_limit", {"value": 5})

    for _ in range(2):  # the second has nothing to remove
        response = write("DELETE", "settings/snooze_limit")

        assert_answer(response, 200, {"key": "snooze_limit", "kind": "int", "value": 3, "default": 3})
        assert changes(admin, user) == []


def test_the_days_before_a_due_move_the_next_reminder(write, conn, user) -> None:
    due = items.Day(NOW.date() + timedelta(days=30), NOW.date() + timedelta(days=30))
    item_id = items.create(conn, user, NOW, "Pagar la luz", dates={"due": due}).item_id

    def next_reminder():
        with as_user(conn, user):
            return follow_up.next_reminder_in(conn, user, item_id)

    before = next_reminder()

    assert write("PUT", "settings/due_lead_days", {"value": 10}).status_code == 200

    assert next_reminder() != before


def zone_stored(admin, user) -> str:
    return admin.execute("SELECT timezone FROM app_user WHERE id = %s", [user]).fetchone()[0]


def test_a_zone_is_stored_and_shown_with_the_settings(write, admin, user) -> None:
    response = write("PUT", "timezone", {"name": "Europe/Madrid"})

    assert_answer(response, 200, {"timezone": "Europe/Madrid"})
    assert zone_stored(admin, user) == "Europe/Madrid"
    assert write("GET", "settings").json()["timezone"] == "Europe/Madrid"


@pytest.mark.parametrize("name", ["localtime", "CET", "Lima", ""])
def test_a_name_that_is_no_zone_is_refused(write, admin, user, name) -> None:
    assert_answer(write("PUT", "timezone", {"name": name}), 422, {"error": "invalid"})

    assert zone_stored(admin, user) == "America/Lima"


def test_a_repeated_zone_change_leaves_a_newer_zone(write, conn, admin, user) -> None:
    write("PUT", "timezone", {"name": "Europe/Madrid"}, key="once")
    accounts.set_timezone(conn, user, "America/Bogota", NOW)

    response = write("PUT", "timezone", {"name": "Europe/Madrid"}, key="once")

    assert_answer(response, 200, {"timezone": "America/Bogota"})
    assert zone_stored(admin, user) == "America/Bogota"


def test_another_users_zone_is_unchanged(write, admin) -> None:
    other = uuid.uuid4()
    SEEDS["app_user"](admin, other)
    before = zone_stored(admin, other)

    assert write("PUT", "timezone", {"name": "Europe/Madrid"}).status_code == 200

    assert zone_stored(admin, other) == before
