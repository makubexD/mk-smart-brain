"""A `channel.Message` and its facts to the text and keyboard of a chat. Pure.

`facts` holds every item of the message. Text is sent as it is, with no `parse_mode`.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, tzinfo

from brain import callbacks
from brain.callbacks import pack
from brain.channel import Line, Message
from brain.texts import texts

Button = dict[str, str]
Keyboard = list[list[Button]]

BUTTON_TITLE_CHARS = 20
MAX_TEXT_UTF16_UNITS = 4096  # Telegram's limit of one message

# Every key the bot says, with its placeholders.
_KEYS = {
    "done": (), "tick": ("title",), "hour": (), "later": (), "tomorrow": (), "more": (), "back": (), "undo": (),
    "drop": (), "keep": (), "skip": (), "swap": (), "snooze_all": (), "write_whatsapp": (), "write_telegram": (),
    "undo_named": ("title",), "not_close": (), "forgave": (), "returned": (), "kept": (), "swapped": (),
    "settled": ("title",), "released": ("title", "titles"), "above_balance": ("amount", "currency"),
    "tap_failed": (), "done_one": ("title",), "done_group": ("title",), "more_group": ("title",), "late": ("time",),
    "late_many": ("time", "count"), "below": (), "state_done": (), "state_dropped": (), "state_snoozed": (),
    "state_skipped": (), "owed": ("dates",), "ask": (), "check_top": (), "check_bottom": (), "turn": ("title",),
    "already": (), "gone": (), "money_left": ("amount", "currency"), "paid": (), "forgiven": (), "keep_money": (),
    "recorded": ("amount", "currency"), "not_saved": (), "no_files": (), "help": (),
    "weekdays": (), "months": (),
}  # fmt: skip
for _name, _placeholders in _KEYS.items():
    texts.declare(f"bot.{_name}", *_placeholders)


@dataclass(frozen=True)
class Facts:
    """What the buttons of a line need to know of its item."""

    count: int  # completions, ticks left out
    revision: int  # of the snooze
    day: int  # the occurrence day's ordinal, or 0
    repeats: bool
    bill: bool
    turn_anchor: date | None
    completion_id: uuid.UUID | None  # what an undo of a done takes back
    closing: int | None  # for a morning check, the ordinal of the day a tick closes
    ticked: bool


def render(
    message: Message,
    facts: Mapping[uuid.UUID, Facts],
    tick_counts: Mapping[uuid.UUID, int],
    zone: tzinfo,
    check_days: Mapping[uuid.UUID, int] | None = None,
) -> tuple[str, Keyboard]:
    """`check_days` holds the days a sent check's buttons name; they win over `closing`."""
    if message.kind == "check":
        return _check(message, facts, tick_counts, check_days or {})
    alone = len(message.lines) == 1
    text = "\n".join(_line_text(line, zone) for line in message.lines)
    keyboard = []
    for line in message.lines:
        keyboard.append(_line_buttons(line, facts[line.item_id], alone))
        if line.state == "live":
            keyboard.append([{"text": _say(f"write_{link.kind}"), "url": link.url} for link in line.links])
    if message.snooze_all:
        keyboard.append([_button(_say("snooze_all"), callbacks.SHOW_SNOOZE_ALL)])
    return text, [row for row in keyboard if row]


def options(line: Line, facts: Facts) -> Keyboard:
    """The «Más» keyboard of a line."""
    snoozes = [
        _snooze("hour", line, facts, callbacks.SNOOZE_HOUR),
        _snooze("later", line, facts, callbacks.SNOOZE_LATER),
        _snooze("tomorrow", line, facts, callbacks.SNOOZE_TOMORROW),
    ]
    others = [_button(_say("drop"), callbacks.DROP, line.item_id)]
    if facts.repeats and not facts.bill:
        others.append(_button(_say("skip"), callbacks.SKIP, line.item_id, facts.day))
    others.append(_button(_say("back"), callbacks.BACK))
    return [snoozes, others]


def fits(text: str) -> bool:
    return len(text.encode("utf-16-le")) // 2 <= MAX_TEXT_UTF16_UNITS


def day_text(day: date, this_year: int) -> str:
    """As «vie 15 ene», with the year when it is not `this_year`."""
    words = f"{_say('weekdays').split()[day.weekday()]} {day.day} {_say('months').split()[day.month - 1]}"
    return words if day.year == this_year else f"{words} {day.year}"


def _say(name: str, **values: object) -> str:
    return texts.render(f"bot.{name}", **values)


def _button(text: str, code: str, *parts: uuid.UUID | int | str) -> Button:
    return {"text": text, "callback_data": pack(code, *parts)}


def _snooze(name: str, line: Line, facts: Facts, choice: str) -> Button:
    return _button(_say(name), callbacks.SNOOZE, line.item_id, choice, facts.revision)


def _short(title: str) -> str:
    return title if len(title) <= BUTTON_TITLE_CHARS else title[: BUTTON_TITLE_CHARS - 1] + "…"


def _line_text(line: Line, zone: tzinfo) -> str:
    rows = [_say("turn", title=line.title) if line.kind == "turn" else line.title]
    if line.late_since:
        time = line.late_since.astimezone(zone).strftime("%H:%M")
        many = line.count > 1
        rows.append(_say("late_many", time=time, count=line.count) if many else _say("late", time=time))
    if line.owed:
        # The newest owed date stands for the current year: the layout does not know today.
        this_year = max(line.owed).year
        rows.append(_say("owed", dates=", ".join(day_text(day, this_year) for day in line.owed)))
    if line.state == "below":
        rows.append(_say("below"))
    elif line.state != "live":
        rows.append(_say(f"state_{line.state}"))
    elif line.kind == "ask":
        rows.append(_say("ask"))
    return "\n".join(rows)


def _line_buttons(line: Line, facts: Facts, alone: bool) -> list[Button]:
    """`alone`: the only line of its message, so its buttons need no title."""
    item = line.item_id
    if line.state != "live":
        undo = _say("undo") if alone else _say("undo_named", title=_short(line.title))
        if line.state == "done" and facts.completion_id:
            return [_button(undo, callbacks.UNDO_DONE, item, facts.completion_id)]
        if line.state == "dropped":
            return [_button(undo, callbacks.UNDO_DROP, item)]
        if line.state == "snoozed":
            return [_button(undo, callbacks.UNDO_SNOOZE, item, facts.revision)]
        return []
    if line.kind == "ask":
        return [
            _button(_say("keep"), callbacks.KEEP, item, facts.revision),
            _button(_say("drop"), callbacks.DROP, item),
        ]
    done_text = _say("done") if alone else _say("done_group", title=_short(line.title))
    done = [] if facts.bill else [_button(done_text, callbacks.DONE, item, facts.count)]
    if line.kind == "turn":
        anchor = facts.turn_anchor
        swap = [_button(_say("swap"), callbacks.SWAP_TURN, item, anchor.toordinal())] if anchor else []
        return done + swap
    if not alone:
        return [*done, _button(_say("more_group", title=_short(line.title)), callbacks.MORE, item)]
    return [
        *done,
        _snooze("hour", line, facts, callbacks.SNOOZE_HOUR),
        _snooze("tomorrow", line, facts, callbacks.SNOOZE_TOMORROW),
        _button(_say("more"), callbacks.MORE, item),
    ]


def _check(
    message: Message,
    facts: Mapping[uuid.UUID, Facts],
    tick_counts: Mapping[uuid.UUID, int],
    check_days: Mapping[uuid.UUID, int],
) -> tuple[str, Keyboard]:
    titles = "\n".join(line.title for line in message.lines)
    text = f"{_say('check_top')}\n{titles}\n\n{_say('check_bottom')}"
    keyboard = []
    for line in message.lines:
        of_item = facts[line.item_id]
        if of_item.bill:
            continue
        day = check_days.get(line.item_id, of_item.closing)
        if day is None:
            raise ValueError("a check line has no closing day")
        if of_item.ticked:
            label = _say("undo_named", title=line.title)
            keyboard.append([_button(label, callbacks.UNDO_TICK, line.outbox_id, line.item_id, day)])
        else:
            label = _say("tick", title=line.title)
            count = tick_counts[line.item_id]
            keyboard.append([_button(label, callbacks.TICK, line.outbox_id, line.item_id, count, day)])
    return text, keyboard
