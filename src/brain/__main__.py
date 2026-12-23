"""`python -m brain <command>`."""

import argparse
import sys

import psycopg

from brain import admin
from brain.clock import SystemClock
from brain.config import ConfigError
from brain.db.migrate import MigrationError


def _parser():
    parser = argparse.ArgumentParser(prog="python -m brain")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup-database", help="create the database roles and grants")
    commands.add_parser("migrate", help="apply the pending migrations")
    return parser


def _run(arguments, clock):
    match arguments.command:
        case "setup-database":
            return admin.setup_database()
        case "migrate":
            return admin.migrate_database(clock)


def main(argv=None):
    arguments = _parser().parse_args(argv)
    try:
        print(_run(arguments, SystemClock()))
    except (admin.AdminError, ConfigError, MigrationError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except psycopg.Error as error:
        # The server's message may quote values; the code is enough to look it up.
        print(f"error: database error {type(error).__name__} ({error.sqlstate})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
