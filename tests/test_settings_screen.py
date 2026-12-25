"""`/ajustes`: the list, a setting's screen and what its buttons store."""

import uuid

import psycopg
import pytest

from brain import callbacks, screen_text, settings
from test_messages import FRIDAY, NOW, admin, at, conn, create, no_holidays, user  # noqa: F401  fixtures
from test_screens import GONE, Send, data_of, edited, handlers, send, tap  # noqa: F401  fixtures

RESET, BACK = "Volver al predeterminado", "‹ Volver"


def number_of(key: str) -> str:
    """The zone is number 1."""
    return str(screen_text.SETTING_KEYS.index(key) + 2)


def stored(admin: psycopg.Connection, user_id: uuid.UUID) -> list[tuple[str, object]]:
    return admin.execute("SELECT key, value FROM user_setting WHERE user_id = %s ORDER BY key", [user_id]).fetchall()


@pytest.fixture
def opened(send, tap):  # noqa: F811
    """The screen of a setting, reached by its number in `/ajustes`."""

    def opened(key):
        _, keyboard = send("/ajustes")
        return edited(tap(data_of(keyboard, number_of(key))))

    return opened


def test_the_list_numbers_the_zone_and_every_setting(send: Send) -> None:  # noqa: F811
    text, keyboard = send("/ajustes")

    lines = text.split("\n")
    assert lines[:3] == ["Ajustes", "1. Zona horaria: America/Lima", "2. Elementos por página: 8"]
    assert lines[-1] == "18. Código de país: 51"
    assert len(lines) == 19
    assert [[button["text"] for button in row] for row in keyboard] == [
        ["1", "2", "3", "4", "5"], ["6", "7", "8", "9", "10"], ["11", "12", "13", "14", "15"], ["16", "17", "18"]
    ]  # fmt: skip


def test_a_yes_or_no_setting_stores_what_its_button_says(opened, tap, admin, user) -> None:  # noqa: F811
    text, keyboard = opened("morning_check")
    assert text == "Repaso de la mañana\nAhora: sí\nPredeterminado: sí"
    assert [[button["text"] for button in row] for row in keyboard] == [["Sí", "No"], [RESET], [BACK]]

    for _ in range(2):
        text, _keyboard = edited(tap(data_of(keyboard, "No")))

        assert "Ahora: no" in text
        assert stored(admin, user) == [("morning_check", False)]


def test_a_reset_removes_what_was_stored(opened, tap, conn, admin, user) -> None:  # noqa: F811
    settings.registry.set_value(conn, user, "snooze_limit", 5, NOW)
    text, keyboard = opened("snooze_limit")
    default = next(each.default for each in settings.registry.settings() if each.key == "snooze_limit")
    assert "Ahora: 5" in text
    assert [[button["text"] for button in row] for row in keyboard] == [[RESET], [BACK]]

    text, _ = edited(tap(data_of(keyboard, RESET)))

    assert f"Ahora: {default}\nPredeterminado: {default}" in text
    assert stored(admin, user) == []


def test_lunch_as_personal_time_moves_the_reminder_into_lunch(opened, tap, conn, admin, user) -> None:  # noqa: F811
    item_id = create(conn, user, on=FRIDAY)
    query = "SELECT next_fire_at FROM follow_up WHERE item_id = %s"
    [(before,)] = admin.execute(query, [item_id]).fetchall()

    _, keyboard = opened("lunch_is_personal")
    edited(tap(data_of(keyboard, "Sí")))

    [(after,)] = admin.execute(query, [item_id]).fetchall()
    assert (after, after < before) == (at(13, day=FRIDAY), True)


def test_the_zone_has_no_default_and_no_reset(send, tap) -> None:  # noqa: F811
    _, keyboard = send("/ajustes")

    text, keyboard = edited(tap(data_of(keyboard, "1")))

    assert text == "Zona horaria\nAhora: America/Lima"
    assert [[button["text"] for button in row] for row in keyboard] == [[BACK]]


def test_back_draws_the_list_again(send, opened, tap) -> None:  # noqa: F811
    listed = send("/ajustes")
    _, keyboard = opened("snooze_limit")

    assert edited(tap(data_of(keyboard, BACK))) == listed


@pytest.mark.parametrize(
    "parts",
    [
        (callbacks.OPEN_SETTING, "nothing"),
        (callbacks.RESET_SETTING, "nothing"),
        (callbacks.SET_SETTING, "nothing", "1"),
        (callbacks.SET_SETTING, "snooze_limit", "1"),
        (callbacks.SET_SETTING, "morning_check", "2"),
        (callbacks.SET_SETTING, "morning_check"),
        ("?",),
        (),
    ],
    ids=["open unknown", "reset unknown", "set unknown", "yes for a number", "not a choice", "no value",
         "unknown action", "no action"],
)  # fmt: skip
def test_a_tap_that_names_nothing_writes_nothing(tap, admin, user, parts) -> None:  # noqa: F811
    out = tap(callbacks.pack(callbacks.SETTINGS, *parts))

    assert (out.toast, out.calls, stored(admin, user)) == (GONE, (), [])
