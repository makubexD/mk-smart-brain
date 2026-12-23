"""`python -m brain <command>`."""

import argparse
import sys

import psycopg

from brain import admin
from brain.clock import SystemClock
from brain.config import ConfigError
from brain.db.migrate import MigrationError
from brain.db.roles import RoleError


def _parser():
    parser = argparse.ArgumentParser(prog="python -m brain")
    commands = parser.add_subparsers(dest="command", required=True)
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
    return parser


def _run(arguments, clock):
    match arguments.command:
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


def main(argv=None):
    parser = _parser()
    arguments, extra = parser.parse_known_args(argv)
    if extra:
        # Not echoed: it is usually part of a name.
        parser.error("unexpected arguments; quote a name that has spaces")
    try:
        print(_run(arguments, SystemClock()))
    except (admin.AdminError, ConfigError, MigrationError, RoleError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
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
