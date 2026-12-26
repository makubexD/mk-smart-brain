"""What a tap of «Copia de seguridad» does. Only the owner's taps read or write anything: backups hold every user's
data.
"""

import uuid
from datetime import datetime, time
from pathlib import Path

import psycopg

from brain import (
    account_link,
    accounts,
    backup,
    backup_schedule,
    backup_text,
    calendar_store,
    callbacks,
    layout,
    run_state,
    settings,
)  # fmt: skip
from brain.db.session import as_user
from brain.outgoing import Outgoing, edit

# The hour a button holds, as it was written.
_HOURS = {str(hour): hour for hour in range(24)}


def tap(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    record: run_state.Recorder,
    parts: list[str],
    message: dict,
) -> Outgoing:
    """What the tapped message turns into. `record` is the bot's own: `bot.json` has one writer in memory."""
    if user_id != accounts.owner_id(conn):
        return Outgoing(toast=layout.say("gone"))
    with as_user(conn, user_id):
        screen = _screen_in(conn, user_id, at, record.directory, parts)
    if screen is None:
        return Outgoing(toast=layout.say("gone"))
    return Outgoing((edit(message, *screen),))


def _screen_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, state_dir: Path, parts: list[str]
) -> tuple[str, layout.Keyboard] | None:
    """The screen after the tap; None, with nothing written, for what no button of ours holds."""
    match parts:
        case [callbacks.BACKUP_SHOW]:
            pass
        case [callbacks.BACKUP_FREQUENCIES]:
            return backup_text.frequencies()
        case [callbacks.BACKUP_HOURS]:
            return backup_text.hours()
        case [callbacks.BACKUP_SET_FREQUENCY, "never"]:
            return backup_text.confirm_never()
        case [callbacks.BACKUP_SET_FREQUENCY, "never", "1"]:
            settings.registry.set_value_in(conn, user_id, backup_schedule.FREQUENCY_KEY, "never", at)
        case [callbacks.BACKUP_SET_FREQUENCY, frequency] if frequency in backup_schedule.FREQUENCIES:
            settings.registry.set_value_in(conn, user_id, backup_schedule.FREQUENCY_KEY, frequency, at)
        case [callbacks.BACKUP_SET_HOUR, hour] if hour in _HOURS:
            settings.registry.set_value_in(conn, user_id, backup_schedule.TIME_KEY, time(_HOURS[hour]), at)
        case _:
            return None
    return _show_in(conn, user_id, at, state_dir)


def _show_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, state_dir: Path
) -> tuple[str, layout.Keyboard]:
    state = run_state.read(state_dir, backup.STATE)
    size = state.get(backup.OK_SIZE)
    return backup_text.screen(
        run_state.instant(state.get(backup.OK_AT)),
        size if type(size) is int else None,
        run_state.instant(state.get(backup.FAILED_AT)) is not None,
        account_link.account(state_dir),
        settings.registry.value(conn, user_id, backup_schedule.FREQUENCY_KEY),
        settings.registry.value(conn, user_id, backup_schedule.TIME_KEY),
        at,
        calendar_store.zone_of(conn, user_id),
    )
