"""Running the backup tools: an argument list, never a shell, with a timeout.

The database goes in the `PG*` variables, so no password is in an argument. A tool's output is never logged.
"""

import os
import subprocess
from collections.abc import Mapping, Sequence
from datetime import timedelta
from pathlib import Path

from psycopg.conninfo import conninfo_to_dict

_VARIABLES = {
    "host": "PGHOST",
    "hostaddr": "PGHOSTADDR",
    "port": "PGPORT",
    "user": "PGUSER",
    "password": "PGPASSWORD",
    "dbname": "PGDATABASE",
    "sslmode": "PGSSLMODE",
    "options": "PGOPTIONS",
    "connect_timeout": "PGCONNECT_TIMEOUT",
}


class ToolError(Exception):
    """Names the program and how it ended: an exit status, `timeout` or `missing`."""

    def __init__(self, tool: str, status: int | str) -> None:
        super().__init__(f"{tool} failed, status={status}")
        self.tool = tool
        self.status = status


def environment(dsn: str, database: str | None = None) -> dict[str, str]:
    """The process environment with the connection of `dsn`, to `database` when given."""
    parts = conninfo_to_dict(dsn)
    if database is not None:
        parts["dbname"] = database
    return {**os.environ, **{variable: str(parts[key]) for key, variable in _VARIABLES.items() if key in parts}}


def run(arguments: Sequence[str], env: Mapping[str, str], timeout: timedelta) -> bytes:
    """The program's standard output. Raises ToolError."""
    tool = Path(arguments[0]).name
    # `from None`: the original exception holds the arguments.
    try:
        done = subprocess.run(
            arguments,
            env=env,
            timeout=timeout.total_seconds(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ToolError(tool, "timeout") from None
    except OSError:
        raise ToolError(tool, "missing") from None
    if done.returncode:
        raise ToolError(tool, done.returncode)
    return done.stdout
