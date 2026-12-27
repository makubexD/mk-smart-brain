"""`/v1/settings` (spec-api.md section 6): what `/ajustes` shows. `api/settings.py` is the configuration of the API."""

import uuid
from typing import Any

import psycopg
from fastapi import APIRouter, Request

from brain import settings, shown_settings
from brain.api import auth, database
from brain.calendar_store import zone_of
from brain.db.session import as_user


def router() -> APIRouter:
    routes = auth.v1_router()

    @routes.get("/settings")
    def read_settings(request: Request, who: auth.Who) -> dict[str, Any]:
        def read(conn: psycopg.Connection) -> dict[str, Any]:
            declared = {setting.key: setting for setting in settings.registry.settings()}
            with as_user(conn, who.user_id):
                return {
                    "timezone": str(zone_of(conn, who.user_id)),
                    "settings": [_shown(conn, who.user_id, declared[key]) for key in shown_settings.SETTING_KEYS],
                }

        return database.run(request, read)

    return routes


def _shown(conn: psycopg.Connection, user_id: uuid.UUID, setting: settings.Setting) -> dict[str, Any]:
    value = settings.registry.value(conn, user_id, setting.key)
    return {"key": setting.key, "kind": setting.kind, "value": value, "default": setting.default}
