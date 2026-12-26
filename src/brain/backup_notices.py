"""Telling the owner that backups fail, that the data came back from one, or how the copy they asked for ended
(spec-operations.md sections 3 to 5).

`bot` sends them itself: the first two when the owner may be reminded, the result at once. Logs carry codes and error
types only.
"""

import logging
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg

from brain import backup, backup_text, layout, lost_updates, run_state, schedule, screen_text
from brain.bot_api import BotApi

log = logging.getLogger(__name__)

# What `restore --recovery` leaves in the state directory, and the key it holds.
RESTORED, BACKUP_AT = "restored", "backup_at"
_TOLD = "told_backup_failure"
# While the mark of a restore cannot be removed, so that it is not told again.
_TOLD_RESTORE = "told_restore"
_FAILURE_NOT_BEFORE, _RESTORED_NOT_BEFORE = "backup_not_before", "restored_not_before"
# The request of «Copiar ahora» whose result the owner has not had yet, and when it was made.
_ASKED, _ASKED_AT, _RESULT_NOT_BEFORE = "backup_asked", "backup_asked_at", "backup_result_not_before"


def ask(record: run_state.Recorder, request: str, now: datetime) -> None:
    """Remember that the result of `request` is owed. Its two keys are always written in one update."""
    record.update(**{_ASKED: request, _ASKED_AT: now, _RESULT_NOT_BEFORE: None})


def asked(record: run_state.Recorder) -> str | None:
    return record.get(_ASKED)


def untold(record: run_state.Recorder) -> bool:
    """Whether the asked copy has ended and its result is still to be sent."""
    return asked(record) is not None and backup.finished(record.directory) == asked(record)


def waiting(record: run_state.Recorder, now: datetime, wait: timedelta) -> bool:
    """Whether a result is expected soon. A clock that moved counts either way."""
    at = run_state.instant(record.get(_ASKED_AT))
    return asked(record) is not None and at is not None and abs(now - at) < wait


def send(
    record: run_state.Recorder,
    conn: psycopg.Connection,
    api: BotApi,
    now: datetime,
    holidays: Mapping[date, str],
    timeout: float,
) -> None:
    """Send whichever notice is waiting."""

    def tell(wait_key: str, what: str, text_in: Callable[[ZoneInfo], str]) -> bool:
        def text_for(calendar: schedule.Calendar) -> str | None:
            if not calendar.is_allowed(schedule.ItemRules(), now, urgent=False):
                return None
            return text_in(calendar.zone)

        return lost_updates.tell_owner(record, conn, api, now, holidays, timeout, wait_key, what, text_for)

    mark = run_state.read(record.directory, RESTORED).get(BACKUP_AT)
    restored_from = run_state.instant(mark)
    if restored_from is not None:
        if mark == record.get(_TOLD_RESTORE):
            _forget_the_restore(record)
        elif tell(_RESTORED_NOT_BEFORE, "restore", lambda zone: _restored(restored_from, now, zone)):
            record.update(**{_TOLD_RESTORE: mark, _RESTORED_NOT_BEFORE: None})
            _forget_the_restore(record)

    # Read once: the result and the failure notice must see the same run.
    state = run_state.read(record.directory, backup.STATE)
    failed = state.get(backup.FAILED_AT)
    request = asked(record)
    if request is not None and state.get(backup.REQUEST_DONE) == request:
        ok = state.get(backup.REQUEST_OK) is True
        text = _result(ok, state.get(backup.OK_SIZE))
        # Asked for, so told at any hour.
        if lost_updates.tell_owner(
            record, conn, api, now, holidays, timeout, _RESULT_NOT_BEFORE, "backup result", lambda _: text
        ):
            told = {} if ok else {_TOLD: failed}
            record.update(**{_ASKED: None, _ASKED_AT: None, _RESULT_NOT_BEFORE: None}, **told)
        elif not ok:
            return
    if run_state.instant(failed) is None or failed == record.get(_TOLD):
        return
    ok_at = run_state.instant(state.get(backup.OK_AT))
    if tell(_FAILURE_NOT_BEFORE, "backup", lambda zone: _failing(ok_at, now, zone)):
        record.update(**{_TOLD: failed, _FAILURE_NOT_BEFORE: None})


def _forget_the_restore(record: run_state.Recorder) -> None:
    try:
        run_state.path_of(record.directory, RESTORED).unlink(missing_ok=True)
    except OSError as error:
        log.error("restore mark not removed, error=%s", type(error).__name__)
    else:
        # A later restore from the same backup is told again.
        record.update(**{_TOLD_RESTORE: None})


def _restored(made: datetime, now: datetime, zone: ZoneInfo) -> str:
    local = made.astimezone(zone)
    day = layout.day_text(local.date(), now.astimezone(zone).year)
    first = layout.say("restored", day=day, time=screen_text.clock_text(local.time()))
    return f"{first}\n{layout.say('restored_lost')}"


def _failing(ok_at: datetime | None, now: datetime, zone: ZoneInfo) -> str:
    if ok_at is None:
        return layout.say("backup_none")
    local, today = ok_at.astimezone(zone), now.astimezone(zone).date()
    at = screen_text.clock_text(local.time())
    if local.date() == today:
        when = layout.say("backup_today", time=at)
    elif local.date() == today - timedelta(days=1):
        when = layout.say("backup_yesterday", time=at)
    else:
        when = layout.say("backup_day", day=layout.day_text(local.date(), today.year), time=at)
    return layout.say("backup_failing", when=when)


def _result(ok: bool, size: object) -> str:
    if not ok:
        return backup_text.say("copy_failed")
    return backup_text.done_text(size if type(size) is int else None)
