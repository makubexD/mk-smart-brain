"""When `jobs` backs up, and what the `copia` check says (spec-operations.md sections 3 and 5).

The run is on a thread of its own, so that the pings go on. Logs carry error types, tools and statuses only.
"""

import logging
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg

from brain import backup, backup_schedule, calendar_store, pg_tools, run_state, settings
from brain.clock import Clock
from brain.config import ConfigError
from brain.db.session import as_user

log = logging.getLogger(__name__)

_STATE = "jobs"
_DUE_SINCE = "backup_due_since"


@dataclass(frozen=True)
class Schedule:
    """What the owner chose."""

    frequency: str
    at: time
    zone: ZoneInfo


def owner_schedule(conn: psycopg.Connection) -> Schedule | None:
    """The active owner's; None with no owner."""
    # `accounts.owner_id` is not for `backup` to execute.
    row = conn.execute("SELECT id FROM app_user WHERE is_owner AND status = 'active'").fetchone()
    if row is None:
        return None
    owner_id: uuid.UUID = row[0]
    with as_user(conn, owner_id):
        return Schedule(
            settings.registry.value(conn, owner_id, backup_schedule.FREQUENCY_KEY),
            settings.registry.value(conn, owner_id, backup_schedule.TIME_KEY),
            calendar_store.zone_of(conn, owner_id),
        )


class Runs:
    def __init__(
        self, config: backup.Config, grace: timedelta, retry: timedelta, directory: Path, clock: Clock
    ) -> None:
        self._config = config
        self._grace = grace
        self._retry = retry
        self._directory = directory
        self._clock = clock
        self._record = run_state.Recorder(directory, _STATE, clock)
        self._executor = ThreadPoolExecutor(max_workers=1)
        self._running: Future | None = None
        # The request whose run has ended: `backup.json` may not be writable.
        self._ended: str | None = None
        # When the last failed run ended: a long one must not use up its own pause. A restart forgets it.
        self._failed_end: datetime | None = None

    def check(self, schedule: Schedule, now: datetime, wait: bool) -> bool:
        """Start a run that is due. Returns what `copia` says, after the run with `wait`."""
        good = self._good(schedule, now)
        self._start_if_due(schedule)
        if wait and self._running is not None:
            self._running.result()
            return self._good(schedule, self._clock.now())
        return good

    def _good(self, schedule: Schedule, now: datetime) -> bool:
        slot = backup_schedule.latest_slot(schedule.frequency, schedule.at, schedule.zone, now)
        ok_at = run_state.instant(run_state.read(self._directory, backup.STATE).get(backup.OK_AT))
        since = self._keep_due_since(backup_schedule.is_outstanding(slot, ok_at, now), ok_at, now)
        if schedule.frequency == "never":
            return True
        if not backup.linked(self._directory):
            log.warning("copia fails, no account is linked")
            return False
        if since is not None and now - since > self._grace:
            log.warning("copia fails, a backup is late")
            return False
        return True

    def _keep_due_since(self, outstanding: bool, ok_at: datetime | None, now: datetime) -> datetime | None:
        """The first pass that found a run outstanding, kept in `jobs.json` across restarts."""
        kept = run_state.instant(self._record.get(_DUE_SINCE))
        if not outstanding:
            since = None
        elif kept is None or (ok_at is not None and kept <= ok_at <= now):
            # A success since then, seen late.
            since = now
        else:
            since = min(kept, now)
        if since != kept:
            self._record.update(**{_DUE_SINCE: since})
        return since

    def _is_due(self, schedule: Schedule, now: datetime) -> bool:
        slot = backup_schedule.latest_slot(schedule.frequency, schedule.at, schedule.zone, now)
        values = run_state.read(self._directory, backup.STATE)
        ok_at = run_state.instant(values.get(backup.OK_AT))
        tried_at = run_state.instant(values.get(backup.TRIED_AT))
        paused_from = max((at for at in (tried_at, self._failed_end) if at is not None), default=None)
        return backup_schedule.is_due(slot, ok_at, paused_from, now, self._retry)

    def _requested(self, now: datetime) -> str | None:
        """The request to run now, whatever the schedule says."""
        request = backup.requested(self._directory)
        if request is None or request == self._ended:
            return None
        values = run_state.read(self._directory, backup.STATE)
        tried_at = run_state.instant(values.get(backup.TRIED_AT))
        # Tried and not done: a killed run. One tried later than now is a clock gone back.
        waiting = values.get(backup.REQUEST_TRIED) == request and tried_at is not None
        return None if waiting and tried_at <= now < tried_at + self._retry else request

    def _start_if_due(self, schedule: Schedule) -> None:
        if self._running is not None and not self._running.done():
            return
        if not backup.linked(self._directory):
            return
        # Read after `done()`: a run that failed during this pass ended later than the pass began.
        now = self._clock.now()
        request = self._requested(now)
        if request is not None or self._is_due(schedule, now):
            self._running = self._executor.submit(self._run, schedule, now, request)

    def _run(self, schedule: Schedule, now: datetime, request: str | None) -> None:
        remote = backup.remote_of(self._config, self._directory)

        def still_due() -> bool:
            # Asked again inside the lock: the command may have just finished one.
            return self._is_due(schedule, now) or (request is not None and self._requested(now) == request)

        done = False
        try:
            backup.run(self._config, self._directory, now, remote, still_due, request)
            done = True
        except backup.AlreadyRunning:
            log.info("another backup is running")
            return
        except pg_tools.ToolError as error:
            log.error("backup failed, error=ToolError, tool=%s, status=%s", error.tool, error.status)
        except ConfigError as error:
            # Its message never holds a configured value.
            log.error("backup failed, %s", error)
        except Exception as error:
            log.error("backup failed, error=%s", type(error).__name__)
        if not done:
            self._failed_end = self._clock.now()
        if request is not None:
            self._ended = request
