"""What a tap of `/horario` does. The bot holds no rule: `availability` says what a week may be."""

import dataclasses
import uuid
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta

import psycopg

from brain import (
    availability,
    calendar_store,
    callbacks,
    follow_up_store,
    layout,
    prompts,
    read_answers,
    schedule,
    screen_text,
    settings,
    week_text,
)  # fmt: skip
from brain.db.session import as_user
from brain.outgoing import Outgoing, edit


def listing(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, holidays: Mapping[date, str]
) -> tuple[str, layout.Keyboard]:
    with as_user(conn, user_id):
        return _week_in(conn, user_id, at, holidays)


def hours_answer(kind: str, days: int, text: str) -> tuple[str, layout.Keyboard]:
    """The typed hours, shown to be saved. Raises ValueError for text that is no range of hours."""
    hours = read_answers.hours(text, kind)
    if hours is None:
        raise ValueError("not a range of hours")
    return week_text.confirm_screen(schedule.Block(kind, _weekdays(days), *hours), days)


def days_answer_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, kind: str, text: str, said_at: datetime
) -> None:
    """Save the typed day or range as days off or worked. Raises ValueError for no date and for one that is over."""
    follow_up_store.schedule_lock(conn, user_id)
    days = read_answers.days(text, said_at, calendar_store.zone_of(conn, user_id))
    if days is None:
        raise ValueError("not a date")
    availability.require_to_come(conn, user_id, at, days[1])
    availability.add_day_in(conn, user_id, at, kind, *days)


def days_off_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime) -> tuple[str, layout.Keyboard]:
    """The screen of «Día libre»: the soonest changes, a page of them."""
    # The holidays do not change which days were saved.
    days = availability.week_in(conn, user_id, at, {}).days
    size = settings.registry.value(conn, user_id, screen_text.PAGE_SIZE_KEY)
    entries = [(day.kind, day.first_day, day.last_day, day.id) for day in days[:size]]
    today = at.astimezone(calendar_store.zone_of(conn, user_id)).date()
    return week_text.days_off_screen(entries, today)


def tap(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    holidays: Mapping[date, str],
    parts: list[str],
    message: dict,
) -> Outgoing:
    """What the tapped message turns into."""
    gone = Outgoing(toast=layout.say("gone"))
    match parts:
        case [callbacks.ASK_HOURS, kind, bits] if kind in availability.KINDS:
            return _ask_hours(kind, bits)
        case [callbacks.SAVE_HOURS, kind, bits, start, end] if kind in availability.KINDS:
            return _save_hours(conn, user_id, at, holidays, message, kind, bits, start, end)
        case [callbacks.ASK_DAYS, kind] if kind in availability.DAY_KINDS:
            question = prompts.Question("days", week_text.say(f"ask_{kind}"), subject=kind)
            return Outgoing(asks=(question,))
    with as_user(conn, user_id):
        match parts:
            case [callbacks.SHOW_WEEK]:
                screen = _week_in(conn, user_id, at, holidays)
            case [callbacks.DAYS_OFF]:
                screen = days_off_in(conn, user_id, at)
            case [callbacks.OFF_DAY, number]:
                today = at.astimezone(calendar_store.zone_of(conn, user_id)).date()
                # A button of another day names none of these two.
                offered = {str(day.toordinal()): day for day in (today, today + timedelta(days=1))}
                if number not in offered:
                    return gone
                availability.add_day_in(conn, user_id, at, "off", offered[number])
                screen = days_off_in(conn, user_id, at)
            case [callbacks.REMOVE_DAY, packed]:
                if not _remove_day(conn, user_id, at, packed):
                    return gone
                screen = days_off_in(conn, user_id, at)
            case [callbacks.WEEK_KIND, kind] if kind in availability.KINDS:
                screen = week_text.kind_screen(kind, _blocks_in(conn, user_id, at, holidays, kind))
            case [callbacks.PICK_DAYS | callbacks.DROP_DAYS as action, kind, bits] if kind in availability.KINDS:
                days = _days(bits)
                if days is None:
                    return gone
                if action == callbacks.PICK_DAYS:
                    screen = week_text.days_screen(kind, _blocks_in(conn, user_id, at, holidays, kind), days)
                elif not days:
                    return Outgoing(toast=week_text.say("which"))
                else:
                    _drop_days(conn, user_id, at, holidays, kind, days)
                    screen = _week_in(conn, user_id, at, holidays)
            case _:
                return gone
    return Outgoing((edit(message, *screen),))


def _remove_day(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, packed: str) -> bool:
    """Whether the button named a change that was still there."""
    try:
        change_id = callbacks.to_id(packed)
    except ValueError:
        return False
    return availability.remove_day_in(conn, user_id, at, change_id)


def _ask_hours(kind: str, bits: str) -> Outgoing:
    days = _days(bits)
    if days is None:
        return Outgoing(toast=layout.say("gone"))
    if not days:
        return Outgoing(toast=week_text.say("which"))
    question = prompts.Question("hours", week_text.say("ask_hours"), subject=kind, seen=days)
    return Outgoing(asks=(question,))


def _save_hours(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    holidays: Mapping[date, str],
    message: dict,
    kind: str,
    bits: str,
    start: str,
    end: str,
) -> Outgoing:
    """Put the hours on the chosen weekdays; the other days keep theirs."""
    days, starts, ends = _days(bits), _clock(start), _clock(end)
    if not days or starts is None or ends is None or starts == ends:
        return Outgoing(toast=layout.say("gone"))
    try:
        with as_user(conn, user_id):
            # Before the kept blocks are read, so that no other change is written over.
            follow_up_store.schedule_lock(conn, user_id)
            kept = _without_days(_blocks_in(conn, user_id, at, holidays, kind), days)
            new = schedule.Block(kind, _weekdays(days), starts, ends)
            availability.set_blocks_in(conn, user_id, at, kind, [*kept, new])
            screen = _week_in(conn, user_id, at, holidays)
    except ValueError:
        # What is left after the checks above: sleep that leaves no minute of a day awake.
        return Outgoing(toast=week_text.say("no_awake"))
    return Outgoing((edit(message, *screen),))


def _clock(part: str) -> time | None:
    """The time a button holds; None for what no button of ours holds."""
    try:
        return datetime.strptime(part, week_text.CLOCK_PART).time() if len(part) == 4 else None
    except ValueError:
        return None


def _weekdays(days: int) -> tuple[int, ...]:
    return tuple(weekday for weekday in range(1, 8) if days & 1 << weekday - 1)


def _without_days(blocks: list[schedule.Block], days: int) -> list[schedule.Block]:
    """The blocks with the chosen weekdays taken off."""
    kept = []
    for block in blocks:
        weekdays = tuple(weekday for weekday in block.weekdays if not days & 1 << weekday - 1)
        if weekdays:
            kept.append(dataclasses.replace(block, weekdays=weekdays))
    return kept


def _days(bits: str) -> int | None:
    """The chosen weekdays; None for what no button of ours holds."""
    try:
        days = callbacks.to_int(bits)
    except ValueError:
        return None
    return days if days <= week_text.ALL_DAYS else None


def _week_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, holidays: Mapping[date, str]
) -> tuple[str, layout.Keyboard]:
    week = availability.week_in(conn, user_id, at, holidays)
    zone = calendar_store.zone_of(conn, user_id)
    days = {kind: [(day.first_day, day.last_day) for day in week.days if day.kind == kind] for kind in ("off", "work")}
    return week_text.week_screen(
        week.blocks,
        days_off=days["off"],
        work_days=days["work"],
        trips=[(trip.first_day, trip.last_day) for trip in week.trips],
        holiday=week.next_holiday,
        this_year=at.astimezone(zone).year,
    )


def _blocks_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, holidays: Mapping[date, str], kind: str
) -> list[schedule.Block]:
    week = availability.week_in(conn, user_id, at, holidays)
    return [block for block in week.blocks if block.kind == kind]


def _drop_days(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    holidays: Mapping[date, str],
    kind: str,
    days: int,
) -> None:
    """Take the kind off the chosen weekdays; the other days keep their hours."""
    follow_up_store.schedule_lock(conn, user_id)
    kept = _without_days(_blocks_in(conn, user_id, at, holidays, kind), days)
    availability.set_blocks_in(conn, user_id, at, kind, kept)
