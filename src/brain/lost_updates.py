"""Telling the owner that what was written while the bot was off may be lost (spec-operations.md section 5).

The gap is kept in the state file of `bot` until the notice goes, so a restart does not forget it. Logs carry codes and
error types only.
"""

import logging
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg

from brain import accounts, layout, run_state
from brain.bot_api import BAD_TOKEN_CODES, BotApi, Refused, Unreachable
from brain.calendar_store import load_calendar_in
from brain.db.session import as_user
from brain.telegram_channel import chat_id_of

log = logging.getLogger(__name__)

_SINCE, _UNTIL = "lost_since", "lost_until"
_NOT_BEFORE = "lost_not_before"  # the end of the wait Telegram asked for
# A refusal that another try may not get: a bad token, a blocked bot, a limit. Any other would come again.
_KEPT_CODES = (*BAD_TOKEN_CODES, 403, 429)


def note_gap(record: run_state.Recorder, now: datetime, longest: timedelta) -> None:
    """Before this poll's cycle is written: remember a time without polls longer than `longest`."""
    last = run_state.instant(record.get(run_state.LAST_CYCLE))
    if last is None or now - last <= longest:
        return
    # A notice still waiting keeps where its gap began.
    since = run_state.instant(record.get(_SINCE)) or last
    record.update(**{_SINCE: since, _UNTIL: now})


def send_notice(
    record: run_state.Recorder,
    conn: psycopg.Connection,
    api: BotApi,
    now: datetime,
    holidays: Mapping[date, str],
    timeout: float,
) -> None:
    """Send the notice that is waiting, if there is one and the owner is awake."""
    since = run_state.instant(record.get(_SINCE))
    until = run_state.instant(record.get(_UNTIL))
    if since is None or until is None:
        return
    not_before = run_state.instant(record.get(_NOT_BEFORE))
    if not_before is not None and now < not_before:
        return
    try:
        owner = accounts.owner_id(conn)
        if owner is None:
            return
        with as_user(conn, owner):
            calendar = load_calendar_in(conn, owner, now, holidays)
            chat_id = chat_id_of(conn, owner)
        if chat_id is None or calendar.is_asleep(now):
            return
        params = {"chat_id": chat_id, "text": _text(since, until, now, calendar.zone)}
        api.call("sendMessage", params, timeout=timeout)
    except Unreachable as error:
        log.warning("lost updates notice not sent, code=%s", error.code)
        return
    except Refused as error:
        log.warning("lost updates notice refused, code=%s", error.code)
        if error.code in _KEPT_CODES:
            if error.retry_after:
                record.update(**{_NOT_BEFORE: now + timedelta(seconds=error.retry_after)})
            return
    except Exception as error:
        # A lost connection is for the loop to open again; nothing else here may stop the bot.
        if conn.closed:
            raise
        log.error("lost updates notice failed, error=%s", type(error).__name__)
        return
    record.update(**{_SINCE: None, _UNTIL: None, _NOT_BEFORE: None})


def _text(since: datetime, until: datetime, now: datetime, zone: ZoneInfo) -> str:
    this_year = now.astimezone(zone).year
    first, last = (layout.day_text(at.astimezone(zone).date(), this_year) for at in (since, until))
    return "\n".join((layout.say("lost_gap", since=first, until=last), layout.say("lost_resend")))
