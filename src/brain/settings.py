"""Per-user settings: each module declares its keys, and a user's row holds only what they changed."""

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import time

from psycopg.types.json import Jsonb

from brain.db.session import as_user, require_user

log = logging.getLogger(__name__)

_TYPES = {"bool": bool, "int": int, "str": str, "time": time}


@dataclass(frozen=True)
class Setting:
    key: str
    kind: str  # bool, int, str or time
    default: object
    module: str
    validate: Callable[[object], bool] | None = None


def _check(setting, value):
    """Raise ValueError unless `value` is allowed for `setting`."""
    # An exact type: bool is a subclass of int.
    valid = type(value) is _TYPES[setting.kind]
    if valid and setting.kind == "time":
        valid = not (value.second or value.microsecond or value.tzinfo)
    if not valid or (setting.validate and not setting.validate(value)):
        raise ValueError(f"not a valid value for {setting.key}")


def _decode(setting, stored):
    if setting.kind == "time":
        if not (isinstance(stored, str) and re.fullmatch(r"\d\d:\d\d", stored)):
            raise ValueError(f"not a valid value for {setting.key}")
        stored = time.fromisoformat(stored)
    _check(setting, stored)
    return stored


class Registry:
    def __init__(self):
        self._settings = {}
        self._subscribers = {}

    def declare(self, setting):
        if setting.key in self._settings:
            raise ValueError(f"{setting.key} is already declared")
        if setting.kind not in _TYPES:
            raise ValueError(f"{setting.key}: unknown kind")
        _check(setting, setting.default)
        self._settings[setting.key] = setting

    def settings(self):
        return list(self._settings.values())

    def on_change(self, key, callback):
        """Call `callback(conn, user_id, at)` inside the transaction of every change to `key`."""
        self._settings[key]  # KeyError for a key nobody declared
        self._subscribers.setdefault(key, []).append(callback)

    def get(self, conn, user_id, key):
        with as_user(conn, user_id):
            return self.value(conn, user_id, key)

    def value(self, conn, user_id, key):
        """Like `get`, inside a transaction already set to the user, as a subscriber is."""
        setting = self._settings[key]
        require_user(conn, user_id)
        # The filter matters: `ticker` bypasses row security.
        row = conn.execute(
            "SELECT value FROM user_setting WHERE user_id = %s AND key = %s", [user_id, key]
        ).fetchone()
        if row is None:
            return setting.default
        try:
            return _decode(setting, row[0])
        except ValueError:
            log.warning("stored value of %s is no longer valid, user_id=%s", key, user_id)
            return setting.default

    def set_value(self, conn, user_id, key, value, at):
        with as_user(conn, user_id):
            self.set_value_in(conn, user_id, key, value, at)

    def set_value_in(self, conn, user_id, key, value, at):
        """Like `set_value`, inside a transaction already set to the user."""
        setting = self._settings[key]
        _check(setting, value)
        stored = value.strftime("%H:%M") if setting.kind == "time" else value
        require_user(conn, user_id)
        conn.execute(
            "INSERT INTO user_setting (user_id, key, value) VALUES (%s, %s, %s)"
            " ON CONFLICT (user_id, key) DO UPDATE SET value = EXCLUDED.value",
            [user_id, key, Jsonb(stored)],
        )
        self._notify(conn, user_id, key, at)

    def reset(self, conn, user_id, key, at):
        with as_user(conn, user_id):
            self.reset_in(conn, user_id, key, at)

    def reset_in(self, conn, user_id, key, at):
        """Like `reset`, inside a transaction already set to the user."""
        self._settings[key]
        require_user(conn, user_id)
        conn.execute("DELETE FROM user_setting WHERE user_id = %s AND key = %s", [user_id, key])
        self._notify(conn, user_id, key, at)

    def _notify(self, conn, user_id, key, at):
        for callback in self._subscribers.get(key, []):
            callback(conn, user_id, at)


# Modules declare into this one; tests make their own.
registry = Registry()
