"""What a tap of `/ajustes` does. The bot holds no rule: `settings.registry` says what a value may be."""

import uuid
from datetime import datetime

import psycopg

from brain import callbacks, calendar_store, layout, settings, settings_text
from brain.db.session import as_user
from brain.outgoing import Call, Outgoing
from brain.screen_text import SETTING_KEYS

# What a button of a yes or no setting carries.
_CHOICES = {"1": True, "0": False}


def listing(conn: psycopg.Connection, user_id: uuid.UUID) -> tuple[str, layout.Keyboard]:
    with as_user(conn, user_id):
        return _list_in(conn, user_id)


def tap(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, parts: list[str], message: dict
) -> Outgoing:
    """What the tapped message turns into."""
    with as_user(conn, user_id):
        screen = _screen_in(conn, user_id, at, parts)
    if screen is None:
        return Outgoing(toast=layout.say("gone"))
    text, keyboard = screen
    params = {"chat_id": message["chat"]["id"], "message_id": message["message_id"], "text": text}
    return Outgoing((Call("editMessageText", params | {"reply_markup": {"inline_keyboard": keyboard}}),))


def _screen_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, parts: list[str]
) -> tuple[str, layout.Keyboard] | None:
    """The screen after the tap; None, with nothing written, for what no button of ours holds."""
    match parts:
        case [callbacks.SETTINGS_LIST]:
            return _list_in(conn, user_id)
        case [callbacks.OPEN_ZONE]:
            return settings_text.zone_screen(calendar_store.zone_of(conn, user_id).key)
        case [callbacks.OPEN_SETTING, key] if key in SETTING_KEYS:
            pass
        case [callbacks.RESET_SETTING, key] if key in SETTING_KEYS:
            settings.registry.reset_in(conn, user_id, key, at)
        case [callbacks.SET_SETTING, key, choice] if key in SETTING_KEYS and choice in _CHOICES:
            if _setting(key).kind != "bool":
                return None
            settings.registry.set_value_in(conn, user_id, key, _CHOICES[choice], at)
        case _:
            return None
    return settings_text.setting_screen(_setting(key), settings.registry.value(conn, user_id, key))


def _list_in(conn: psycopg.Connection, user_id: uuid.UUID) -> tuple[str, layout.Keyboard]:
    values = [
        (setting.key, settings.registry.value(conn, user_id, setting.key))
        for setting in settings.registry.settings()
    ]
    return settings_text.list_screen(calendar_store.zone_of(conn, user_id).key, values)


def _setting(key: str) -> settings.Setting:
    [found] = [setting for setting in settings.registry.settings() if setting.key == key]
    return found
