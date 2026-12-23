"""The commands the owner runs on the server."""

import psycopg
from psycopg.conninfo import conninfo_to_dict

from brain.config import ConfigError, load
from brain.db.migrate import migrate
from brain.db.roles import create_roles, prepare_database
from brain.db.session import connect

_LOGIN_ROLES = ("owner", "app", "ticker", "backup")


class AdminError(Exception):
    """A command that cannot be done. Never holds a configured value, a name or a chat id."""


def _connect(key):
    """A connection with the DSN under `key` of the configuration."""
    dsn = load([key])[key]
    try:
        return connect(dsn)
    except psycopg.Error:
        # libpq's message may quote the DSN.
        raise AdminError(f"could not connect with {key}") from None


def _password(config, role):
    key = f"{role}_dsn"
    try:
        parts = conninfo_to_dict(config[key])
    except psycopg.Error:
        raise ConfigError(f"{key} is not a valid DSN") from None
    if parts.get("user") != role or not parts.get("password"):
        raise ConfigError(f"{key} must have the user {role} and a password")
    return parts["password"]


def setup_database():
    config = load(["superuser_dsn", *(f"{role}_dsn" for role in _LOGIN_ROLES)])
    passwords = {role: _password(config, role) for role in _LOGIN_ROLES}
    with _connect("superuser_dsn") as conn:
        create_roles(conn, passwords)
        prepare_database(conn)
    return "database roles are set up"


def migrate_database(clock):
    with _connect("owner_dsn") as conn:
        done = migrate(conn, None, clock.now())
    return f"migrations applied: {len(done)}"
