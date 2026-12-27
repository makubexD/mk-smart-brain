"""The commands the owner runs on the server."""

import re
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import psycopg
from psycopg.conninfo import conninfo_to_dict

from brain import accounts, api_keys, availability, lists
from brain.clock import Clock
from brain.config import ConfigError, load
from brain.db.migrate import migrate
from brain.db.roles import create_roles, prepare_database
from brain.db.session import as_user, connect
from brain.errors import NotFound

_LOGIN_ROLES = ("owner", "app", "ticker", "backup")

# Each is called as `seed(conn, user_id, at)`, inside the transaction that creates a user.
NEW_USER_SEEDS = [lists.seed_categories_in, availability.seed_week_in]


class AdminError(Exception):
    """A command that cannot be done. Never holds a configured value, a name or a chat id."""


def _connect(key):
    """A connection with the DSN under `key` of the configuration."""
    dsn = load([key])[key]
    try:
        return connect(dsn)
    except psycopg.Error, UnicodeError:
        # libpq's message may quote the DSN.
        raise AdminError(f"could not connect with {key}") from None


def _password(config, role):
    key = f"{role}_dsn"
    try:
        parts = conninfo_to_dict(config[key])
    except psycopg.Error, UnicodeError:
        raise ConfigError(f"{key} is not a valid DSN") from None
    if parts.get("user") != role or not parts.get("password"):
        raise ConfigError(f"{key} must have the user {role} and a password")
    return parts["password"]


def _dsn_parts(config: dict[str, str], key: str) -> dict[str, str]:
    try:
        return conninfo_to_dict(config[key])
    except psycopg.Error, UnicodeError:
        raise ConfigError(f"{key} is not a valid DSN") from None


def database_of(config: dict[str, str], key: str) -> str | None:
    parts = _dsn_parts(config, key)
    return parts.get("dbname") or parts.get("user")


def _place_of(config: dict[str, str], key: str) -> tuple[str | None, ...]:
    """The database and the server as written: one unset and one set differ."""
    parts = _dsn_parts(config, key)
    return (database_of(config, key), *(parts.get(name) for name in ("service", "host", "hostaddr", "port")))


def database_config():
    """The DSNs of `config.toml`, all naming one server and database, and the password of each login role."""
    config = load(["superuser_dsn", *(f"{role}_dsn" for role in _LOGIN_ROLES)])
    passwords = {role: _password(config, role) for role in _LOGIN_ROLES}
    for role in _LOGIN_ROLES:
        # Otherwise the wrong database would be prepared, and that looks like success.
        if _place_of(config, f"{role}_dsn") != _place_of(config, "superuser_dsn"):
            raise ConfigError(f"{role}_dsn and superuser_dsn name different servers or databases")
    return config, passwords


def setup_database():
    _config, passwords = database_config()
    with _connect("superuser_dsn") as conn:
        create_roles(conn, passwords)
        prepare_database(conn)
    return "database roles are set up"


def migrate_database(clock):
    with _connect("owner_dsn") as conn:
        done = migrate(conn, None, clock.now())
    return f"migrations applied: {len(done)}"


def _check_telegram_id(telegram_id):
    # The sender's numeric id: a @username would be stored and never match.
    if not re.fullmatch(r"[1-9][0-9]{0,18}", telegram_id):
        raise AdminError("the Telegram id must be the number, not the @username")


def _existing_user(conn, user_id):
    if not conn.execute("SELECT 1 FROM app_user WHERE id = %s", [user_id]).fetchone():
        raise AdminError("no such user")


def _user_id(text):
    try:
        return uuid.UUID(text)
    except ValueError:
        raise AdminError("no such user") from None


def create_owner(telegram_id, name, clock):
    _check_telegram_id(telegram_id)
    if not name.strip():
        raise AdminError("the name is empty")
    user_id, at = uuid.uuid4(), clock.now()
    with _connect("owner_dsn") as conn, as_user(conn, user_id):
        # A short wait: while this one queues for the lock, so does every sign-in behind it.
        conn.execute("SET LOCAL lock_timeout = '5s'")
        # Without FORCE the owner sees every user. The lock it takes also makes a second call wait.
        conn.execute("ALTER TABLE app_user NO FORCE ROW LEVEL SECURITY")
        if conn.execute("SELECT 1 FROM app_user LIMIT 1").fetchone():
            raise AdminError("a user already exists")
        conn.execute(
            "INSERT INTO app_user (id, display_name, is_owner, created_at) VALUES (%s, %s, true, %s)",
            [user_id, name.strip(), at],
        )
        conn.execute("ALTER TABLE app_user FORCE ROW LEVEL SECURITY")
        conn.execute(
            "INSERT INTO user_identity (user_id, channel, external_id, linked_at) VALUES (%s, 'telegram', %s, %s)",
            [user_id, telegram_id, at],
        )
        for seed in NEW_USER_SEEDS:
            seed(conn, user_id, at)
    return f"owner created: {user_id}"


def relink(user, telegram_id, clock):
    """Replace a user's Telegram account."""
    _check_telegram_id(telegram_id)
    user_id = _user_id(user)
    with _connect("owner_dsn") as conn:
        try:
            with as_user(conn, user_id):
                _existing_user(conn, user_id)
                conn.execute(
                    "INSERT INTO user_identity (user_id, channel, external_id, linked_at)"
                    " VALUES (%s, 'telegram', %s, %s)"
                    " ON CONFLICT (user_id, channel) DO UPDATE"
                    " SET external_id = EXCLUDED.external_id, linked_at = EXCLUDED.linked_at, blocked_at = NULL",
                    [user_id, telegram_id, clock.now()],
                )
        except psycopg.errors.UniqueViolation:
            raise AdminError("that Telegram id is linked to another user") from None
    return f"relinked user {user_id}"


def disable(user: str) -> str:
    return f"disabled user {_set_status(user, 'disabled')}"


def enable(user: str) -> str:
    return f"enabled user {_set_status(user, 'active')}"


def _set_status(user: str, status: str) -> uuid.UUID:
    user_id = _user_id(user)
    with _connect("owner_dsn") as conn, as_user(conn, user_id):
        _existing_user(conn, user_id)
        conn.execute("UPDATE app_user SET status = %s WHERE id = %s", [status, user_id])
    return user_id


def _owner(conn: psycopg.Connection) -> uuid.UUID:
    user_id = accounts.owner_id(conn)
    if user_id is None:
        raise AdminError("there is no owner: run create-owner first")
    return user_id


def create_api_key(name: str, private: bool, clock: Clock) -> str:
    with _connect("app_dsn") as conn:
        user_id = _owner(conn)
    # `app` cannot insert a key.
    with _connect("owner_dsn") as conn:
        try:
            with as_user(conn, user_id):
                key = api_keys.create_in(conn, user_id, clock.now(), name, private)
        except ValueError as error:
            # The messages of `api_keys` never quote the name.
            raise AdminError(str(error)) from None
    return f"{key}\nKeep it now: it will not be shown again."


def _key_line(key: api_keys.ApiKey, zone: ZoneInfo) -> str:
    def written(at: datetime) -> str:
        return f"{at.astimezone(zone):%Y-%m-%d %H:%M}"

    private = "private" if key.can_see_private else "no private"
    used = "never used" if key.last_used_at is None else f"last used {written(key.last_used_at)}"
    return f"{key.name} · {private} · created {written(key.created_at)} · {used}"


def list_api_keys() -> str:
    with _connect("app_dsn") as conn:
        user_id = _owner(conn)
        with as_user(conn, user_id):
            keys = api_keys.list_in(conn, user_id)
            zone = ZoneInfo(conn.execute("SELECT timezone FROM app_user WHERE id = %s", [user_id]).fetchone()[0])
    return "\n".join(_key_line(key, zone) for key in keys) or "no keys"


def revoke_api_key(name: str, clock: Clock) -> str:
    with _connect("app_dsn") as conn:
        user_id = _owner(conn)
        try:
            with as_user(conn, user_id):
                key = api_keys.find_in(conn, user_id, name)
                api_keys.revoke_in(conn, user_id, clock.now(), key.id)
        except NotFound, ValueError:
            raise AdminError("no such key") from None
    return "key revoked"
