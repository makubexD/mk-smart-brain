"""The process that reports whether the others work, by pinging healthchecks.io (spec-operations.md section 5).

It reads their state files and the database, as `backup`. It also makes the scheduled backups (`backup_runs`), writing
`jobs.json` and `backup.json`. Logs carry check names, statuses and error types only: never a DSN or a ping address.
"""

import logging
import math
import re
import time as timer
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from brain import backup, backup_runs, config, health, run_state
from brain.clock import Clock
from brain.db.session import check_dsn, connect_as

log = logging.getLogger(__name__)
# Their messages hold the address, which is a secret.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.CRITICAL)

_FILE = "jobs.toml"
_ROLE = "backup"
# The checks, as named in healthchecks.io and in the logs.
_ALIVE, _TELEGRAM, _COPY, _API = "vivo", "telegram", "copia", "api"
# `api` by its service name in `compose.yaml`.
_API_HEALTH = "http://api:8765/health"
_API_UP = {"status": "up"}
_DEFAULT_NUMBERS = {
    "health_every_minutes": 1,
    "stale_minutes": 5,
    "stuck_minutes": 30,
    "ping_timeout_seconds": 10,
    "connect_timeout_seconds": 10,
    "statement_timeout_seconds": 30,
    "keep_all_days": 7,
    "keep_daily_days": 90,
    "backup_grace_hours": 24,
    "backup_retry_minutes": 30,
    "backup_timeout_seconds": 1800,
    "request_check_seconds": 5,
}
_MIN_HEALTH_EVERY_MINUTES = 1
# What healthchecks.io answers to a ping it took. A wrong address gets a 200 with another body.
_PING_TAKEN = "OK"
_FAIL_SUFFIX = "/fail"


@dataclass(frozen=True)
class Config:
    backup_dsn: str = field(repr=False)
    ping_vivo: str = field(repr=False)  # empty: not pinged
    ping_telegram: str = field(repr=False)
    health_every: timedelta
    stale: timedelta
    stuck: timedelta
    ping_timeout: timedelta
    connect_timeout: timedelta
    statement_timeout: timedelta
    ping_copia: str = field(repr=False)
    backup: backup.Config
    backup_grace: timedelta
    backup_retry: timedelta
    request_check: timedelta
    ping_api: str = field(repr=False)


# A remote of `rclone.conf` and a folder in it. No `:local:` and no path.
_REMOTE_FOLDER = re.compile(r"[^:/]+:.+")


def load_config() -> Config:
    required = config.load(["backup_dsn", "backup_folder", "backup_public_key"], _FILE)
    if not _REMOTE_FOLDER.fullmatch(required["backup_folder"]):
        # A bare path would be a copy on this same disk, counted as a good one.
        raise config.ConfigError(f"backup_folder is not <rclone remote>:<folder> in {_FILE}")
    addresses = config.load_optional(["ping_vivo", "ping_telegram", "ping_copia", "ping_api"], _FILE)
    for key, address in addresses.items():
        _check_address(key, address)
    numbers = config.load_numbers(_DEFAULT_NUMBERS, _FILE)
    if numbers["health_every_minutes"] < _MIN_HEALTH_EVERY_MINUTES:
        raise config.ConfigError(f"health_every_minutes is less than {_MIN_HEALTH_EVERY_MINUTES} in {_FILE}")
    return Config(
        required["backup_dsn"],
        addresses["ping_vivo"],
        addresses["ping_telegram"],
        timedelta(minutes=numbers["health_every_minutes"]),
        timedelta(minutes=numbers["stale_minutes"]),
        timedelta(minutes=numbers["stuck_minutes"]),
        timedelta(seconds=numbers["ping_timeout_seconds"]),
        timedelta(seconds=numbers["connect_timeout_seconds"]),
        timedelta(seconds=numbers["statement_timeout_seconds"]),
        addresses["ping_copia"],
        backup.Config(
            required["backup_dsn"],
            required["backup_folder"],
            required["backup_public_key"],
            numbers["keep_all_days"],
            numbers["keep_daily_days"],
            timedelta(seconds=numbers["backup_timeout_seconds"]),
        ),
        timedelta(hours=numbers["backup_grace_hours"]),
        timedelta(minutes=numbers["backup_retry_minutes"]),
        timedelta(seconds=numbers["request_check_seconds"]),
        addresses["ping_api"],
    )


def _check_address(key: str, address: str) -> None:
    """Empty, or an address that `/fail` can be put after."""
    if not address:
        return
    try:
        parts = urlsplit(address)
    except ValueError:
        parts = None
    if not parts or parts.scheme != "https" or not parts.netloc or set("?#") & set(address) or address.endswith("/"):
        raise config.ConfigError(f"{key} is not an https address with no query and no trailing slash in {_FILE}")


def run(settings: Config, clock: Clock, holidays: Mapping[date, str], client: httpx.Client, once: bool = False) -> None:
    """Check and ping every `settings.health_every` until the process ends. With `once`, one pass."""
    directory = run_state.directory()
    check_dsn(settings.backup_dsn, "backup_dsn")
    addresses = (
        (_ALIVE, settings.ping_vivo),
        (_TELEGRAM, settings.ping_telegram),
        (_COPY, settings.ping_copia),
        (_API, settings.ping_api),
    )
    for name, address in addresses:
        if not address:
            log.info("check %s has no address and is not pinged", name)
    backup.empty_work(directory)
    watch = _Watch(settings, directory, clock, holidays, client, started=clock.now(), once=once)
    if once:
        watch.check()
        return
    while True:
        try:
            watch.check()
        except config.ConfigError:
            raise
        except Exception as error:
            log.error("the pass failed, error=%s", type(error).__name__)
        _wait(watch)


def _wait(watch: _Watch) -> None:
    """Until the next pass is due, or a copy is asked for."""
    left = watch.settings.health_every
    while left > timedelta():
        step = min(left, watch.settings.request_check)
        timer.sleep(step.total_seconds())
        left -= step
        if watch.asked_anew():
            return


@dataclass
class _Watch:
    settings: Config
    directory: Path
    clock: Clock
    holidays: Mapping[date, str]
    client: httpx.Client
    started: datetime
    once: bool
    seen: dict[uuid.UUID, datetime] = field(default_factory=dict)  # the overdue rows, kept between passes
    last_pass: datetime | None = None
    hurried: str | None = None  # the last request a pass was made early for
    runs: backup_runs.Runs = field(init=False)

    def __post_init__(self) -> None:
        self.runs = backup_runs.Runs(
            self.settings.backup,
            self.settings.backup_grace,
            self.settings.backup_retry,
            self.directory,
            self.clock,
        )

    def check(self) -> None:
        now = self.clock.now()
        self._forget_after_a_pause(now)
        states = {process: run_state.read(self.directory, process) for process in health.PROCESSES}
        database_up, telegram, schedule = self._ask_database(states, now)
        alive = health.alive(database_up, states, now, self.settings.stale)
        # Just started, the others may not have completed a cycle yet: silence, not a failure.
        if alive or self.once or now - self.started >= self.settings.stale:
            self._ping(_ALIVE, self.settings.ping_vivo, alive)
        # Just started, a problem may be one left by a process that has not run yet.
        if telegram is not None and (telegram or self.once or now - self.started >= self.settings.stale):
            self._ping(_TELEGRAM, self.settings.ping_telegram, telegram)
        if self.settings.ping_api:
            api_up = self._api_answers()
            # Just started, `api` may not be up yet.
            if api_up or self.once or now - self.started >= self.settings.stale:
                self._ping(_API, self.settings.ping_api, api_up)
        # Last, since with `once` it waits for the backup.
        if schedule is not None:
            self._ping(_COPY, self.settings.ping_copia, self.runs.check(schedule, now, wait=self.once))

    def asked_anew(self) -> bool:
        """Whether a request is waiting that no pass was made early for. Once each, so that `jobs` never spins."""
        request = backup.requested(self.directory)
        if request is None or request == self.hurried:
            return False
        self.hurried = request
        return True

    def _forget_after_a_pause(self, now: datetime) -> None:
        """A suspended machine or a moved clock: nothing watched the rows in between."""
        longest = self.settings.health_every + self.settings.stale
        if self.last_pass is not None and abs(now - self.last_pass) > longest:
            self.seen.clear()
        self.last_pass = now

    def _ask_database(
        self, states: Mapping[str, dict], now: datetime
    ) -> tuple[bool, bool | None, backup_runs.Schedule | None]:
        """Whether the database answered, what the `telegram` check says, and when the owner wants backups."""
        args = (states, now, self.settings.stuck, self.holidays, self.seen)
        try:
            with connect_as(self._dsn(), _ROLE, "backup_dsn") as conn:
                return True, health.telegram_ok(conn, *args), backup_runs.owner_schedule(conn)
        except psycopg.Error as error:
            # The type only: the message may quote the DSN or a value.
            log.error("database error=%s", type(error).__name__)
            return False, health.telegram_ok(None, *args), None

    def _dsn(self) -> str:
        """The configured one with the timeouts, so that a database that hangs cannot stop the pings."""
        statement_ms = int(self.settings.statement_timeout.total_seconds() * 1000)
        # A keyword replaces the DSN's own, so its options are carried over.
        configured = conninfo_to_dict(self.settings.backup_dsn).get("options", "")
        return make_conninfo(
            self.settings.backup_dsn,
            connect_timeout=math.ceil(self.settings.connect_timeout.total_seconds()),
            options=f"{configured} -c statement_timeout={statement_ms}".strip(),
        )

    def _api_answers(self) -> bool:
        try:
            response = self.client.get(_API_HEALTH, timeout=self.settings.ping_timeout.total_seconds())
            up = response.is_success and response.json() == _API_UP
        except (httpx.HTTPError, ValueError) as error:
            log.warning("api fails, error=%s", type(error).__name__)
            return False
        if not up:
            log.warning("api fails, status=%s", response.status_code)
        return up

    def _ping(self, name: str, address: str, good: bool) -> None:
        if not address:
            return
        url = address if good else address + _FAIL_SUFFIX
        try:
            response = self.client.get(url, timeout=self.settings.ping_timeout.total_seconds())
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            log.warning("ping failed: check %s, error=%s", name, type(error).__name__)
            return
        if not response.is_success or response.text != _PING_TAKEN:
            log.warning("ping failed: check %s, status=%s", name, response.status_code)
