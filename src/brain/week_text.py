"""The words and buttons of `/horario`. Pure: the week is read already."""

import uuid
from collections.abc import Sequence
from datetime import date, time

from brain import callbacks, layout, schedule, screen_text
from brain.layout import Keyboard, day_text, fits
from brain.screen_text import button
from brain.texts import texts

_EVERY_DAY = (1, 2, 3, 4, 5, 6, 7)
_SHORTEST_RUN = 3
ALL_DAYS = 0b1111111
# The groups of days offered for a change.
_GROUPS = (("all", ALL_DAYS), ("workweek", 0b0011111), ("weekend", 0b1100000))
_DAYS_PER_ROW = 4
# A time in a button: a part cannot hold «:».
CLOCK_PART = "%H%M"

_KEYS = (
    "sleep",
    "work",
    "lunch",
    "which",
    "all",
    "workweek",
    "weekend",
    "pick",
    "remove_days",
    "day_off",
    "trip",
    "set_hours",
    "ask_hours",
    "save",
    "cancel",
    "no_awake",
    "days_title",
    "no_days",
    "other_days",
    "work_day",
    "work_mark",
    "ask_off",
    "ask_work",
)
for _name in _KEYS:
    texts.declare(f"week.{_name}")
texts.declare("week.remove", "number")


def say(name: str) -> str:
    return texts.render(f"week.{name}")


def week_screen(
    blocks: Sequence[schedule.Block],
    *,
    days_off: Sequence[tuple[date, date]],
    work_days: Sequence[tuple[date, date]],
    trips: Sequence[tuple[date, date]],
    holiday: tuple[date, str] | None,
    this_year: int,
) -> tuple[str, Keyboard]:
    """The week and what is coming. A part with nothing to show has no line; ranges are (first, last) days."""
    lines = [screen_text.say("week"), *_block_lines(blocks), screen_text.say("free")]
    coming = []
    for key, ranges in (("days_off", days_off), ("work_days", work_days), ("trips", trips)):
        if ranges:
            days = ", ".join(range_words(first, last, this_year) for first, last in ranges)
            coming.append(screen_text.say(key, days=days))
    if holiday:
        day, name = holiday
        coming.append(screen_text.say("holiday", day=day_text(day, this_year), name=name))
    text = "\n".join([*lines, *(["", *coming] if coming else [])])
    while not fits(text):
        text = screen_text.clip(text, len(text) * 9 // 10)
    kinds = [_week_button(say(kind), callbacks.WEEK_KIND, kind) for kind in ("sleep", "work", "lunch")]
    trip = button(say("trip"), callbacks.TRIP, callbacks.TRIP_LIST)
    return text, [kinds, [_week_button(say("day_off"), callbacks.DAYS_OFF), trip]]


def kind_screen(kind: str, blocks: Sequence[schedule.Block]) -> tuple[str, Keyboard]:
    """The saved hours of one kind, and the groups of days to change."""
    lines = _block_lines(blocks)
    text = "\n".join([*lines, *([""] if lines else []), say("which")])
    groups = [_week_button(say(name), callbacks.PICK_DAYS, kind, days) for name, days in _GROUPS]
    pick = _week_button(say("pick"), callbacks.PICK_DAYS, kind, 0)
    return text, [groups, [pick], [_week_button(screen_text.say("back"), callbacks.SHOW_WEEK)]]


def days_screen(kind: str, blocks: Sequence[schedule.Block], days: int) -> tuple[str, Keyboard]:
    """A button for each weekday, marked when chosen, and what can be done with the chosen ones."""
    buttons = []
    for bit, name in enumerate(layout.say("weekdays").split()):
        mark = screen_text.say("done_mark") if days & 1 << bit else ""
        buttons.append(_week_button(mark + name.capitalize(), callbacks.PICK_DAYS, kind, days ^ 1 << bit))
    keyboard = [buttons[start : start + _DAYS_PER_ROW] for start in range(0, len(buttons), _DAYS_PER_ROW)]
    set_hours = _week_button(say("set_hours"), callbacks.ASK_HOURS, kind, days)
    keyboard.append([set_hours, _week_button(say("remove_days"), callbacks.DROP_DAYS, kind, days)])
    keyboard.append([_week_button(screen_text.say("back"), callbacks.WEEK_KIND, kind)])
    return "\n".join(_block_lines(blocks)) or say("which"), keyboard


def confirm_screen(block: schedule.Block, days: int) -> tuple[str, Keyboard]:
    """The new hours, not saved yet. `days` are the bits of the block's weekdays."""
    starts, ends = (at.strftime(CLOCK_PART) for at in (block.starts, block.ends))
    save = _week_button(say("save"), callbacks.SAVE_HOURS, block.kind, days, starts, ends)
    return "\n".join(_block_lines([block])), [[save, _week_button(say("cancel"), callbacks.SHOW_WEEK)]]


def days_off_screen(entries: Sequence[tuple[str, date, date, uuid.UUID]], today: date) -> tuple[str, Keyboard]:
    """The coming changes, each as (kind, first day, last day, id), and what adds or removes one."""
    lines, removals = [say("days_title")], []
    for number, (kind, first, last, change_id) in enumerate(entries, 1):
        mark = f" {say('work_mark')}" if kind == "work" else ""
        lines.append(f"{number}. {range_words(first, last, today.year)}{mark}")
        label = texts.render("week.remove", number=number)
        removals.append(_week_button(label, callbacks.REMOVE_DAY, change_id))
    if not entries:
        lines.append(say("no_days"))
    keyboard = [
        [
            _week_button(screen_text.say("today"), callbacks.OFF_DAY, today.toordinal()),
            _week_button(layout.say("tomorrow").capitalize(), callbacks.OFF_DAY, today.toordinal() + 1),
            _week_button(say("other_days"), callbacks.ASK_DAYS, "off"),
        ],
        [_week_button(say("work_day"), callbacks.ASK_DAYS, "work")],
        *[removals[start : start + _DAYS_PER_ROW] for start in range(0, len(removals), _DAYS_PER_ROW)],
        [_week_button(screen_text.say("back"), callbacks.SHOW_WEEK)],
    ]
    return "\n".join(lines), keyboard


def _week_button(label: str, action: str, *values: uuid.UUID | int | str) -> layout.Button:
    return button(label, callbacks.WEEK, action, *values)


def _block_lines(blocks: Sequence[schedule.Block]) -> list[str]:
    """One line for each kind and hours, with all its weekdays."""
    weekdays_of: dict[tuple[str, time, time], set[int]] = {}
    for block in blocks:
        weekdays_of.setdefault((block.kind, block.starts, block.ends), set()).update(block.weekdays)
    lines = []
    for (kind, starts, ends), weekdays in weekdays_of.items():
        when = screen_text.say(
            "hours",
            days=_weekday_words(sorted(weekdays)),
            start=screen_text.clock_text(starts),
            end=screen_text.clock_text(ends),
        )
        lines.append(screen_text.say(kind, when=when))
    return lines


def _weekday_words(weekdays: Sequence[int]) -> str:
    """Of ISO weekdays in order: «todos los días», «lun a vie», «lun, mié»."""
    if tuple(weekdays) == _EVERY_DAY:
        return screen_text.say("every_day")
    names = layout.say("weekdays").split()
    runs: list[list[int]] = []
    for day in weekdays:
        if runs and day == runs[-1][-1] + 1:
            runs[-1].append(day)
        else:
            runs.append([day])
    words = []
    for run in runs:
        if len(run) < _SHORTEST_RUN:
            words += [names[day - 1] for day in run]
        else:
            words.append(screen_text.say("weekdays", first=names[run[0] - 1], last=names[run[-1] - 1]))
    return ", ".join(words)


def range_words(first: date, last: date, this_year: int) -> str:
    """One day as «lun 8 feb»; more as «10 al 15 mar» or «28 mar al 2 abr», with no weekday."""
    if first == last:
        return day_text(first, this_year)
    same_month = (first.year, first.month) == (last.year, last.month)
    from_words = str(first.day) if same_month else month_day(first, this_year)
    return screen_text.say("days", first=from_words, last=month_day(last, this_year))


def month_day(day: date, this_year: int) -> str:
    """As «12 mar», with the year when it is not `this_year`."""
    words = f"{day.day} {layout.say('months').split()[day.month - 1]}"
    return words if day.year == this_year else f"{words} {day.year}"
