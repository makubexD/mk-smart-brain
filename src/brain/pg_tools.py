"""Running the backup tools: an argument list, never a shell, with a timeout.

The database goes in the `PG*` variables, so no password is in an argument. A tool's output is never logged.
"""

import os
import subprocess
from collections.abc import Mapping, Sequence
from datetime import timedelta
from pathlib import Path

from psycopg.conninfo import conninfo_to_dict
from psycopg.pq import Conninfo

from brain.config import ConfigError

# The variable of each connection option that has one, as libpq itself lists them.
_VARIABLES = {option.keyword.decode(): option.envvar.decode() for option in Conninfo.get_defaults() if option.envvar}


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
    unknown = sorted(set(parts) - set(_VARIABLES))
    if unknown:
        # The tools would connect without it, perhaps less safely.
        raise ConfigError(f"a database address has options the backup tools cannot take: {', '.join(unknown)}")
    return {**os.environ, **{_VARIABLES[key]: str(value) for key, value in parts.items()}}


def run(arguments: Sequence[str], env: Mapping[str, str], timeout: timedelta) -> bytes:
    """The program's standard output. Raises ToolError."""
    tool = Path(arguments[0]).name
    # `from None`: the original exception holds the arguments.
    try:
        done = subprocess.run(  # noqa: S603  a list, no shell; listed remote names must match our pattern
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
