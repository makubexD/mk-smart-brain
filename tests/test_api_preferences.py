"""spec-api.md section 6: the settings the bot shows, and the time zone."""

import subprocess
import sys

from api_client import get
from brain import backup_schedule, settings, shown_settings
from brain.db.session import as_user
from conftest import USER_B
from seed import SEEDS
from test_api_lists import app, call, make_key  # noqa: F401  fixtures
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
