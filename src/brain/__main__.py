"""`python -m brain <command>`."""

import argparse
import logging
import signal
import sys
from pathlib import Path

import httpx
import psycopg
import uvicorn

from brain import (
    admin,
    backup,
    bot,
    holidays,
    init_config,
    jobs,
    pg_tools,
    restore,
    run_state,
    sender,
    signin_chat,
    ticker,
)
from brain.api import database as api_database
from brain.api import settings as api_settings
from brain.api.app import create_app, server_config
from brain.bot_api import BotApi
from brain.clock import Clock, SystemClock
from brain.config import ConfigError
from brain.db.migrate import MigrationError
from brain.db.roles import RoleError
from brain.db.session import check_dsn, connect_as
from brain.telegram_channel import TelegramChannel


def _parser():
    parser = argparse.ArgumentParser(prog="python -m brain")
    commands = parser.add_subparsers(dest="command", required=True)
    first = commands.add_parser("init-config", help="write the first configuration, with generated passwords")
    first.add_argument("home", type=Path, help="where the app's files live")
    first.add_argument("--examples", type=Path, required=True, help="the folder of the example files")
    commands.add_parser("setup-database", help="create the database roles and grants")
    commands.add_parser("migrate", help="apply the pending migrations")
    create = commands.add_parser("create-owner", help="create the first user")
    create.add_argument("--telegram-id", required=True)
    create.add_argument("--name", required=True)
    relink = commands.add_parser("relink", help="replace a user's Telegram account")
    relink.add_argument("--user", required=True)
    relink.add_argument("--telegram-id", required=True)
    disable = commands.add_parser("disable", help="stop answering a user")
    disable.add_argument("--user", required=True)
    enable = commands.add_parser("enable", help="answer a disabled user again")
    enable.add_argument("--user", required=True)
    key = commands.add_parser("create-api-key", help="make a key of the API, shown once")
    key.add_argument("--name", required=True)
    key.add_argument("--private", action="store_true", help="the key also reads private items")
    commands.add_parser("list-api-keys", help="show the keys of the API, never a key itself")
    revoke = commands.add_parser("revoke-api-key", help="stop a key of the API")
    revoke.add_argument("--name", required=True)
    tick = commands.add_parser("ticker", help="queue the reminders that are due, until stopped")
    tick.add_argument("--once", action="store_true", help="one pass, then exit")
    send = commands.add_parser("sender", help="send what is queued, until stopped")
    send.add_argument("--once", action="store_true", help="one pass, then exit")
    listen = commands.add_parser("bot", help="answer what is written and tapped in Telegram, until stopped")
    listen.add_argument("--once", action="store_true", help="one poll, then exit")
    watch = commands.add_parser("jobs", help="ping healthchecks.io about the other processes, until stopped")
    watch.add_argument("--once", action="store_true", help="one pass, then exit")
    commands.add_parser("api", help="serve the HTTP API, until stopped")
    commands.add_parser("backup", help="back up the database now")
    rebuild = commands.add_parser("restore", help="rebuild an empty PostgreSQL from a backup")
    rebuild.add_argument("copy", type=Path, help="the encrypted backup")
    rebuild.add_argument("--identity", type=Path, required=True, help="the file with the private key")
    kind = rebuild.add_mutually_exclusive_group(required=True)
    kind.add_argument("--recovery", action="store_true", help="the real one: the bot tells you about it")
    kind.add_argument("--drill", action="store_true", help="a test: leaves no mark")
    return parser


def _set_up_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # Its warnings quote the server's messages, which may quote values.
    logging.getLogger("psycopg").setLevel(logging.CRITICAL)


def _run_ticker(once, clock):
    _set_up_logging()
    dsn = ticker.load_dsn()
    record = run_state.Recorder(run_state.directory(), "ticker", clock)
    return f"queued: {ticker.run(dsn, clock, holidays.load(), once, record)}"


def _run_sender(once: bool, clock: Clock) -> str:
    _set_up_logging()
    settings = sender.load_config()
    record = run_state.Recorder(run_state.directory(), "sender", clock)
    with httpx.Client() as client:
        chat = TelegramChannel(
            BotApi(settings.bot_token, client),
            lambda: connect_as(settings.app_dsn, "app", "app_dsn"),
            settings.send_timeout.total_seconds(),
        )
        return f"sent: {sender.run(settings, chat, clock, holidays.load(), once, record)}"


def _run_bot(once: bool, clock: Clock) -> str:
    _set_up_logging()
    settings = bot.load_config()
    check_dsn(settings.app_dsn, "app_dsn")
    record = run_state.Recorder(run_state.directory(), "bot", clock)

    def connect():
        return connect_as(settings.app_dsn, "app", "app_dsn")

    if not once:
        # So that stopping the service confirms the last update, as Ctrl+C does.
        signal.signal(signal.SIGTERM, signal.default_int_handler)
    with httpx.Client() as client:
        api = BotApi(settings.bot_token, client)
        chat = TelegramChannel(api, connect, settings.send_timeout_seconds)
        days_off = holidays.load()
        sign_in = signin_chat.SignIn(
            client,
            settings.google_client_id,
            settings.google_client_secret,
            settings.backup_remote,
            settings.send_timeout_seconds,
            record,
        )
        handlers = bot.ChatHandlers(clock, days_off, record, settings.backup_wait, sign_in)
        listener = bot.Bot(api, connect, clock, chat, days_off, settings, handlers, record, sign_in)
        try:
            return f"handled: {listener.run(once)}"
        finally:
            listener.close()


def _run_jobs(once: bool, clock: Clock) -> str:
    _set_up_logging()
    settings = jobs.load_config()
    with httpx.Client() as client:
        jobs.run(settings, clock, holidays.load(), client, once)
    return "checked"


def _run_api(clock: Clock) -> str:
    _set_up_logging()
    settings = api_settings.load_config()
    check_dsn(settings.app_dsn, "app_dsn")
    app = create_app(api_database.opener(settings), clock, settings)
    uvicorn.Server(server_config(app)).run()
    return "stopped"


def _run_backup(clock: Clock) -> str:
    _set_up_logging()
    settings = jobs.load_config()
    check_dsn(settings.backup_dsn, "backup_dsn")
    connect_as(settings.backup_dsn, "backup", "backup_dsn").close()
    directory = run_state.directory()
    remote = backup.remote_of(settings.backup, directory)
    return f"backed up: {backup.run(settings.backup, directory, clock.now(), remote)} bytes"


def _stop_as_interrupted() -> None:
    """Make a hang-up or a stop unwind as Ctrl+C does, so that no unencrypted file stays."""
    for number in (signal.SIGHUP, signal.SIGTERM):
        # Under `nohup` the hang-up stays ignored.
        if signal.getsignal(number) is not signal.SIG_IGN:
            signal.signal(number, signal.default_int_handler)


def _run(arguments, clock):
    if arguments.command in ("backup", "restore"):
        _stop_as_interrupted()
    match arguments.command:
        case "init-config":
            return init_config.run(arguments.home, arguments.examples)
        case "setup-database":
            return admin.setup_database()
        case "migrate":
            return admin.migrate_database(clock)
        case "create-owner":
            return admin.create_owner(arguments.telegram_id, arguments.name, clock)
        case "relink":
            return admin.relink(arguments.user, arguments.telegram_id, clock)
        case "disable":
            return admin.disable(arguments.user)
        case "enable":
            return admin.enable(arguments.user)
        case "create-api-key":
            return admin.create_api_key(arguments.name, arguments.private, clock)
        case "list-api-keys":
            return admin.list_api_keys()
        case "revoke-api-key":
            return admin.revoke_api_key(arguments.name, clock)
        case "ticker":
            return _run_ticker(arguments.once, clock)
        case "sender":
            return _run_sender(arguments.once, clock)
        case "bot":
            return _run_bot(arguments.once, clock)
        case "jobs":
            return _run_jobs(arguments.once, clock)
        case "api":
            return _run_api(clock)
        case "backup":
            return _run_backup(clock)
        case "restore":
            return restore.run(arguments.copy, arguments.identity, arguments.recovery)


def main(argv=None):
    parser = _parser()
    arguments, extra = parser.parse_known_args(argv)
    if extra:
        # Not echoed: it is usually part of a name.
        parser.error("unexpected arguments; quote a name that has spaces")
    try:
        print(_run(arguments, SystemClock()))
    except (
        admin.AdminError,
        ConfigError,
        MigrationError,
        RoleError,
        backup.AlreadyRunning,
        backup.NotLinked,
        backup.NotVerified,
        pg_tools.ToolError,
    ) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        if arguments.command == "restore":
            print("if the data had started going in, drop the database before trying again", file=sys.stderr)
        return 130
    except psycopg.Error as error:
        # The server's message may quote values; the code is enough to look it up.
        print(f"error: database error {type(error).__name__} ({error.sqlstate})", file=sys.stderr)
        return 1
    except Exception as error:
        # A traceback or message could quote a value.
        print(f"error: unexpected {type(error).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
