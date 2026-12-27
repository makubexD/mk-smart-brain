"""What `api.toml` says."""

from dataclasses import dataclass, field

from brain import config
from brain.config import ConfigError

FILE = "api.toml"
_NUMBERS = {
    "list_limit": 50,
    "list_limit_max": 200,
    "body_limit_bytes": 65536,
    "connect_timeout_seconds": 10,
    "statement_timeout_seconds": 30,
    "lock_timeout_seconds": 10,
    # Well below the 100 that PostgreSQL takes, which the other processes share.
    "max_connections": 20,
    "request_keep_days": 30,
}
# These count things; libpq takes a connection timeout in whole seconds only.
_WHOLE = (
    "list_limit",
    "list_limit_max",
    "body_limit_bytes",
    "connect_timeout_seconds",
    "max_connections",
    "request_keep_days",
)


@dataclass(frozen=True)
class ApiSettings:
    app_dsn: str = field(repr=False)
    list_limit: int
    list_limit_max: int
    body_limit_bytes: int
    connect_timeout_seconds: int
    statement_timeout_seconds: float
    lock_timeout_seconds: float
    max_connections: int
    request_keep_days: int
    docs: bool


def load_config() -> ApiSettings:
    texts = config.load(["app_dsn"], FILE)
    numbers = config.load_numbers(_NUMBERS, FILE)
    for key in _WHOLE:
        if type(numbers[key]) is not int:
            raise ConfigError(f"{key} is not a whole number in {FILE}")
    if numbers["list_limit"] > numbers["list_limit_max"]:
        raise ConfigError(f"list_limit is above list_limit_max in {FILE}")
    return ApiSettings(**texts, **numbers, **config.load_flags({"docs": False}, FILE))
