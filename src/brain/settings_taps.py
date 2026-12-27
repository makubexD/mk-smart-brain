"""What a tap and a typed answer of `/ajustes` do. `settings.registry` says what a value may be."""

import uuid
from datetime import datetime

import psycopg

from brain import (
    accounts,
    api_keys,
    backup_schedule,
    backup_text,
    calendar_store,
    callbacks,
    layout,
    prompts,
    settings,
    settings_text,
    words,
)  # fmt: skip
from brain.db.session import as_user
from brain.errors import NotFound
from brain.outgoing import Outgoing, edit
from brain.screen_text import SETTING_KEYS

# What a button of a yes or no setting carries.
_CHOICES = {"1": True, "0": False}


def listing(conn: psycopg.Connection, user_id: uuid.UUID) -> tuple[str, layout.Keyboard]:
    with as_user(conn, user_id):
        return _list_in(conn, user_id)


def tap(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, parts: list[str], message: dict) -> Outgoing:
    """What the tapped message turns into."""
    match parts:
        case [callbacks.ASK_SETTING, key] if key in SETTING_KEYS and _setting(key).kind != "bool":
            question = prompts.Question("setting", settings_text.question(key), subject=key)
            return Outgoing(asks=(question,))
        case [callbacks.ASK_ZONE]:
            return Outgoing(asks=(prompts.Question("zone", settings_text.say("ask_zone")),))
    with as_user(conn, user_id):
        screen = _screen_in(conn, user_id, at, parts)
    if screen is None:
        return Outgoing(toast=layout.say("gone"))
    return Outgoing((edit(message, *screen),))


def keys_tap(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, parts: list[str], message: dict) -> Outgoing:
    """What a tap of «Llaves de la API» turns the message into. Only the owner's taps read or write anything."""
    if user_id != accounts.owner_id(conn):
        return Outgoing(toast=layout.say("gone"))
    with as_user(conn, user_id):
        screen = _keys_screen_in(conn, user_id, at, parts)
    if screen is None:
        return Outgoing(toast=layout.say("gone"))
    return Outgoing((edit(message, *screen),))


def _keys_screen_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, parts: list[str]
) -> tuple[str, layout.Keyboard] | None:
    match parts:
        case [callbacks.KEYS_SHOW]:
            pass
        case [callbacks.KEYS_ASK_REVOKE | callbacks.KEYS_REVOKE as action, text]:
            try:
                key_id = callbacks.to_id(text)
                if action == callbacks.KEYS_REVOKE:
                    api_keys.revoke_in(conn, user_id, at, key_id)
                else:
                    [key] = [key for key in api_keys.list_in(conn, user_id) if key.id == key_id]
                    return settings_text.confirm_revoke(key)
            except ValueError, NotFound:
                return None
        case _:
            return None
    return settings_text.keys_screen(api_keys.list_in(conn, user_id), at, calendar_store.zone_of(conn, user_id))


def _screen_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, parts: list[str]
) -> tuple[str, layout.Keyboard] | None:
    """The screen after the tap; None, with nothing written, for what no button of ours holds."""
    match parts:
        case [callbacks.SETTINGS_LIST]:
            return _list_in(conn, user_id)
        case [callbacks.OPEN_ZONE]:
            return zone_screen_in(conn, user_id)
        case [callbacks.SET_ZONE, place, city]:
            zones = _zones()
            number = callbacks.to_int(place) if place.isascii() and place.isdecimal() else len(zones)
            if number >= len(zones) or zones[number][0] != city:
                return None
            accounts.set_timezone_in(conn, user_id, zones[number][1], at)
            return zone_screen_in(conn, user_id)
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
    return screen_in(conn, user_id, key)


def screen_in(conn: psycopg.Connection, user_id: uuid.UUID, key: str) -> tuple[str, layout.Keyboard]:
    """The screen of the setting with its value now."""
    return settings_text.setting_screen(_setting(key), settings.registry.value(conn, user_id, key))


def answer_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, key: str, text: str) -> None:
    """Store the typed value. Raises ValueError for one the setting does not take."""
    words = text.strip()
    if _setting(key).kind == "int":
        value = callbacks.to_int(words)
    else:
        value = words.upper() if key == "default_currency" else words
    settings.registry.set_value_in(conn, user_id, key, value, at)


def zone_screen_in(conn: psycopg.Connection, user_id: uuid.UUID) -> tuple[str, layout.Keyboard]:
    """The screen of the zone as it is now."""
    cities = [city for city, _zone in _zones()]
    return settings_text.zone_screen(calendar_store.zone_of(conn, user_id).key, cities)


def zone_answer_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, text: str) -> None:
    """Store a typed city of the table, accents and case aside, or a zone's name. Raises ValueError for neither."""
    said = " ".join(text.split())
    zone = words.folded_keys(words.load()["about"]["cities"]).get(words.fold(said), said)
    accounts.set_timezone_in(conn, user_id, zone, at)


def _zones() -> list[tuple[str, str]]:
    """Each zone of the city table once, with the first city that names it."""
    first: dict[str, str] = {}
    for city, zone in words.load()["about"]["cities"].items():
        first.setdefault(zone, city)
    return [(city, zone) for zone, city in first.items()]


def _list_in(conn: psycopg.Connection, user_id: uuid.UUID) -> tuple[str, layout.Keyboard]:
    values = [
        (setting.key, settings.registry.value(conn, user_id, setting.key))
        for setting in settings.registry.settings()
        if setting.module != backup_schedule.MODULE
    ]
    text, keyboard = settings_text.list_screen(calendar_store.zone_of(conn, user_id).key, values)
    if accounts.owner_id(conn) == user_id:
        keyboard.append([backup_text.entry_button()])
        keyboard.append([settings_text.keys_entry_button()])
    return text, keyboard


def _setting(key: str) -> settings.Setting:
    [found] = [setting for setting in settings.registry.settings() if setting.key == key]
    return found
