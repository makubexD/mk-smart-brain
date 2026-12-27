"""The words and buttons of `/ajustes`. Pure: the values are read already.

A button carries the key of its setting, never its number in the list.
"""

import uuid
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from brain import callbacks, screen_text
from brain.api_keys import ApiKey
from brain.layout import Keyboard, day_text
from brain.screen_text import SETTING_KEYS, button
from brain.settings import Setting
from brain.texts import texts

_CITIES_PER_ROW = 3

_KEYS = {"now": ("value",), "default": ("value",), "reset": (), "ask": ("name",), "ask_zone": (), "other": ()}
for _name, _placeholders in _KEYS.items():
    texts.declare(f"config.{_name}", *_placeholders)


_API_KEYS = {
    "title": (), "private": ("name",), "details": ("day", "used"), "used": ("when",), "unused": (),
    "today": ("time",), "yesterday": ("time",), "day": ("day", "time"), "none": (), "revoke": ("name",),
    "ask": ("name",), "yes": (), "no": (),
}  # fmt: skip
for _name, _placeholders in _API_KEYS.items():
    texts.declare(f"keys.{_name}", *_placeholders)


def say(name: str, /, **values: object) -> str:
    return texts.render(f"config.{name}", **values)


def list_screen(zone: str, values: Sequence[tuple[str, object]]) -> tuple[str, Keyboard]:
    """The time zone and each (key, value) of `values`, in the order of `SETTING_KEYS`, a button for each number."""
    ordered = sorted(values, key=lambda pair: SETTING_KEYS.index(pair[0]))
    rows = [("timezone", zone, (callbacks.OPEN_ZONE,))]
    rows += [(key, _value_words(value), (callbacks.OPEN_SETTING, key)) for key, value in ordered]
    lines, numbers = [screen_text.say("settings")], []
    for number, (key, words, parts) in enumerate(rows, 1):
        lines.append(screen_text.say("setting_line", number=number, name=_name_of(key), value=words))
        numbers.append(button(str(number), callbacks.SETTINGS, *parts))
    return "\n".join(lines), screen_text.in_rows(numbers)


def setting_screen(setting: Setting, value: object) -> tuple[str, Keyboard]:
    lines = [_name_of(setting.key), say("now", value=_value_words(value))]
    lines.append(say("default", value=_value_words(setting.default)))
    keyboard = []
    if setting.kind == "bool":
        choices = [("yes", "1"), ("no", "0")]
        keyboard.append(
            [
                button(screen_text.say(word).capitalize(), callbacks.SETTINGS, callbacks.SET_SETTING, setting.key, code)
                for word, code in choices
            ]
        )
    reset = button(say("reset"), callbacks.SETTINGS, callbacks.RESET_SETTING, setting.key)
    if setting.kind == "bool":
        keyboard.append([reset])
    else:
        change = texts.render("edit.change")
        keyboard.append([button(change, callbacks.SETTINGS, callbacks.ASK_SETTING, setting.key), reset])
    keyboard.append(_back())
    return "\n".join(lines), keyboard


def question(key: str) -> str:
    return say("ask", name=_name_of(key))


def zone_screen(zone: str, cities: Sequence[str]) -> tuple[str, Keyboard]:
    """A button for each city, which carries its place in `cities`. The zone is no `Setting`: it has no reset."""
    buttons = [button(city, callbacks.SETTINGS, callbacks.SET_ZONE, place, city) for place, city in enumerate(cities)]
    keyboard = [buttons[start : start + _CITIES_PER_ROW] for start in range(0, len(buttons), _CITIES_PER_ROW)]
    keyboard.append([button(say("other"), callbacks.SETTINGS, callbacks.ASK_ZONE)])
    keyboard.append(_back())
    return "\n".join([_name_of("timezone"), say("now", value=zone)]), keyboard


def keys_entry_button() -> dict[str, str]:
    """The way in to «Llaves de la API», under `/ajustes`."""
    return _keys_button(_say_keys("title"), callbacks.KEYS_SHOW)


def keys_screen(keys: Sequence[ApiKey], now: datetime, zone: ZoneInfo) -> tuple[str, Keyboard]:
    """The live keys, a button to revoke each."""
    today = now.astimezone(zone).date()
    blocks = [_key_block(key, today, zone) for key in keys] or [_say_keys("none")]
    keyboard = [[_keys_button(_say_keys("revoke", name=key.name), callbacks.KEYS_ASK_REVOKE, key.id)] for key in keys]
    keyboard.append(_back())
    return "\n\n".join([_say_keys("title"), *blocks]), keyboard


def confirm_revoke(key: ApiKey) -> tuple[str, Keyboard]:
    yes = _keys_button(_say_keys("yes"), callbacks.KEYS_REVOKE, key.id)
    return _say_keys("ask", name=key.name), [[yes, _keys_button(_say_keys("no"), callbacks.KEYS_SHOW)]]


def _key_block(key: ApiKey, today: date, zone: ZoneInfo) -> str:
    name = _say_keys("private", name=key.name) if key.can_see_private else key.name
    if key.last_used_at is None:
        used = _say_keys("unused")
    else:
        used = _say_keys("used", when=_when(key.last_used_at.astimezone(zone), today))
    day = day_text(key.created_at.astimezone(zone).date(), today.year)
    return f"{name}\n{_say_keys('details', day=day, used=used)}"


def _when(moment: datetime, today: date) -> str:
    at = f"{moment:%H:%M}"
    if moment.date() == today:
        return _say_keys("today", time=at)
    if moment.date() == today - timedelta(days=1):
        return _say_keys("yesterday", time=at)
    return _say_keys("day", day=day_text(moment.date(), today.year), time=at)


def _say_keys(name: str, /, **values: object) -> str:
    return texts.render(f"keys.{name}", **values)


def _keys_button(text: str, action: str, *values: uuid.UUID) -> dict[str, str]:
    return button(text, callbacks.API_KEYS, action, *values)


def _back() -> list[dict[str, str]]:
    return [button(screen_text.say("back"), callbacks.SETTINGS, callbacks.SETTINGS_LIST)]


def _name_of(key: str) -> str:
    return screen_text.say(f"setting_{key}")


def _value_words(value: object) -> str:
    if isinstance(value, bool):
        return screen_text.say("yes" if value else "no")
    if isinstance(value, time):
        return screen_text.clock_text(value)
    return str(value)
