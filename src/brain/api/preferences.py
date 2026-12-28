"""`/v1/settings` and `/v1/timezone` (spec-api.md section 6). `api/settings.py` is the configuration of the API."""

import uuid
from datetime import datetime
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from brain import accounts, settings, shown_settings
from brain.api import auth, database, writes
from brain.calendar_store import zone_of
from brain.db.session import as_user
from brain.errors import NotFound


class NewValue(writes.Body):
    value: bool | int | str  # of the setting's own type, which the registry checks


class NewZone(writes.Body):
    name: str  # a zone name, which `set_timezone_in` checks


def router() -> APIRouter:
    routes = auth.v1_router()

    @routes.get("/settings")
    def read_settings(request: Request, who: auth.Who) -> dict[str, Any]:
        def read(conn: psycopg.Connection) -> dict[str, Any]:
            with as_user(conn, who.user_id):
                return {
                    "timezone": str(zone_of(conn, who.user_id)),
                    "settings": [_shown(conn, who.user_id, _declared(key)) for key in shown_settings.SETTING_KEYS],
                }

        return database.run(request, read)

    @routes.put("/settings/{key}")
    def set_setting(
        request: Request, who: auth.Who, key: str, sent: Annotated[writes.Sent[NewValue], writes.body(NewValue)]
    ) -> JSONResponse:
        setting = _declared(key)

        def work(conn: psycopg.Connection, at: datetime, _: str) -> dict[str, Any]:
            settings.registry.set_value_in(conn, who.user_id, setting.key, sent.fields.value, at)
            return {}

        return writes.once(request, who, sent, work, lambda conn, _: _shown(conn, who.user_id, setting))

    @routes.delete("/settings/{key}")
    def reset_setting(
        request: Request, who: auth.Who, key: str, sent: Annotated[writes.Sent[writes.Body], writes.body(writes.Body)]
    ) -> JSONResponse:
        setting = _declared(key)

        def work(conn: psycopg.Connection, at: datetime, _: str) -> dict[str, Any]:
            settings.registry.reset_in(conn, who.user_id, setting.key, at)
            return {}

        return writes.once(request, who, sent, work, lambda conn, _: _shown(conn, who.user_id, setting))

    @routes.put("/timezone")
    def set_timezone(
        request: Request, who: auth.Who, sent: Annotated[writes.Sent[NewZone], writes.body(NewZone)]
    ) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, _: str) -> dict[str, Any]:
            accounts.set_timezone_in(conn, who.user_id, sent.fields.name, at)
            return {}

        def render(conn: psycopg.Connection, _: dict[str, Any]) -> dict[str, Any]:
            return {"timezone": str(zone_of(conn, who.user_id))}

        return writes.once(request, who, sent, work, render)

    return routes


def _declared(key: str) -> settings.Setting:
    """The setting of a key the bot shows; NotFound for any other."""
    if key not in shown_settings.SETTING_KEYS:
        raise NotFound
    return next(setting for setting in settings.registry.settings() if setting.key == key)


def _shown(conn: psycopg.Connection, user_id: uuid.UUID, setting: settings.Setting) -> dict[str, Any]:
    value = settings.registry.value(conn, user_id, setting.key)
    return {"key": setting.key, "kind": setting.kind, "value": value, "default": setting.default}
