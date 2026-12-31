"""A `channel.Message` and its facts to the text and keyboard of a chat. Pure.

`facts` holds every item of the message. Text is sent as it is, with no `parse_mode`.
"""

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import date, tzinfo

from brain import callbacks
from brain.callbacks import pack
from brain.channel import Line, Link, Message
from brain.texts import texts

Button = dict[str, str]
Keyboard = list[list[Button]]

BUTTON_TITLE_CHARS = 20
# The snoozes a button can name, in the order shown.
_SNOOZES = {
    "hour": callbacks.SNOOZE_HOUR, "later": callbacks.SNOOZE_LATER, "tomorrow": callbacks.SNOOZE_TOMORROW,
}  # fmt: skip
MAX_TEXT_UTF16_UNITS = 4096  # Telegram's limit of one message

# Every key the bot says, with its placeholders.
_KEYS = {
    "done": (), "tick": ("title",), "hour": (), "later": (), "tomorrow": (), "more": (), "back": (), "undo": (),
    "drop": (), "keep": (), "skip": (), "swap": (), "snooze_all": (), "write_whatsapp": (), "write_telegram": (),
    "undo_named": ("title",), "not_close": (), "forgave": (), "returned": (), "kept": (), "swapped": (),
    "settled": ("title",), "released": ("title", "titles"),
    "tap_failed": (), "undone": (), "edit": (), "other_date": (), "trip_return": (),
    "pay_day": (), "saved": (), "done_n": ("number",), "more_n": ("number",), "undo_n": ("number",),
    "swap_n": ("number",), "numbered": ("number", "text"), "link_n": ("label", "number"), "late": ("time",),
    "late_many": ("time", "count"), "below": (), "state_done": (), "state_dropped": (), "state_snoozed": (),
    "state_snoozed_until": ("day", "time"),
    "state_skipped": (), "owed": ("dates",), "ask": (), "check_top": (), "check_bottom": (), "turn": ("title",),
    "already": (), "gone": (), "money_left": ("amount", "currency"), "paid": (), "forgiven": (), "keep_money": (),
    "recorded": ("amount", "currency"), "not_saved": (), "no_files": (), "help": (),
    "weekdays": (), "months": (), "lost_gap": ("since", "until"), "lost_resend": (),
    "backup_failing": ("when",), "backup_none": (), "backup_today": ("time",), "backup_yesterday": ("time",),
    "backup_day": ("day", "time"), "restored": ("day", "time"), "restored_lost": (),
    "holidays_missing": ("years",), "holidays_two": ("first", "second"),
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
    # A number is the line's place in the message, so it stays when the message is edited.
    texts_of_lines = [_line_text(line, zone) for line in message.lines]
    if not alone:
        texts_of_lines = [say("numbered", number=number, text=text) for number, text in enumerate(texts_of_lines, 1)]
    text = "\n".join(texts_of_lines)
    keyboard = []
    for number, line in enumerate(message.lines, 1):
        keyboard.append(_line_buttons(line, facts[line.item_id], alone, number))
        if line.state == "live":
            keyboard.append([_link_button(link, None if alone else number) for link in line.links])
    if message.snooze_all:
        keyboard.append([_button(say("snooze_all"), callbacks.SHOW_SNOOZE_ALL)])
    return text, [row for row in keyboard if row]


def options(line: Line, facts: Facts, offered: Collection[str] = tuple(_SNOOZES)) -> Keyboard:
    """The «Más» keyboard of a line. `offered` are the snoozes that can be chosen now."""
    snoozes = [_snooze(name, line, facts, code) for name, code in _SNOOZES.items() if name in offered]
    snoozes.append(_button(say("other_date"), callbacks.ASK_SNOOZE_DATE, line.item_id, facts.revision))
    others = [
        _button(say("edit"), callbacks.ASK_TITLE, line.item_id),
        _button(say("drop"), callbacks.DROP, line.item_id),
    ]
    if facts.repeats and not facts.bill:
        others.append(_button(say("skip"), callbacks.SKIP, line.item_id, facts.day))
    others.append(_button(say("back"), callbacks.BACK))
    return [snoozes, others]


def snooze_all_options(offered: Collection[str]) -> Keyboard:
    """What «Posponer todo» turns into."""
    row = [_button(say(name), callbacks.SNOOZE_ALL, code) for name, code in _SNOOZES.items() if name in offered]
    row.append(_button(say("other_date"), callbacks.ASK_SNOOZE_ALL_DATE))
    return [row, [_button(say("back"), callbacks.BACK)]]


def fits(text: str) -> bool:
    return len(text.encode("utf-16-le")) // 2 <= MAX_TEXT_UTF16_UNITS


def day_text(day: date, this_year: int) -> str:
    """As «vie 15 ene», with the year when it is not `this_year`."""
    words = f"{say('weekdays').split()[day.weekday()]} {day.day} {say('months').split()[day.month - 1]}"
    return words if day.year == this_year else f"{words} {day.year}"


def say(name: str, **values: object) -> str:
    return texts.render(f"bot.{name}", **values)


def _button(text: str, code: str, *parts: uuid.UUID | int | str) -> Button:
    return {"text": text, "callback_data": pack(code, *parts)}


def _link_button(link: Link, number: int | None) -> Button:
    label = say(f"write_{link.kind}")
    return {"text": label if number is None else say("link_n", label=label, number=number), "url": link.url}


def _snooze(name: str, line: Line, facts: Facts, choice: str) -> Button:
    return _button(say(name), callbacks.SNOOZE, line.item_id, choice, facts.revision)


def short(title: str) -> str:
    return title if len(title) <= BUTTON_TITLE_CHARS else title[: BUTTON_TITLE_CHARS - 1] + "…"


def _line_text(line: Line, zone: tzinfo) -> str:
    rows = [say("turn", title=line.title) if line.kind == "turn" else line.title]
    if line.late_since:
        time = line.late_since.astimezone(zone).strftime("%H:%M")
        many = line.count > 1
        rows.append(say("late_many", time=time, count=line.count) if many else say("late", time=time))
    if line.owed:
        # The newest owed date stands for the current year: the layout does not know today.
        this_year = max(line.owed).year
        rows.append(say("owed", dates=", ".join(day_text(day, this_year) for day in line.owed)))
    if line.state == "below":
        rows.append(say("below"))
    elif line.again_at:
        day, time = day_text(line.again_at.date(), line.again_year), line.again_at.strftime("%H:%M")
        rows.append(say("state_snoozed_until", day=day, time=time))
    elif line.state != "live":
        rows.append(say(f"state_{line.state}"))
    elif line.kind == "ask":
        rows.append(say("ask"))
    return "\n".join(rows)


def _line_buttons(line: Line, facts: Facts, alone: bool, number: int) -> list[Button]:
    """`alone`: the only line of its message, so its buttons need no number."""
    item = line.item_id
    if line.state != "live":
        undo = say("undo") if alone else say("undo_n", number=number)
        if line.state == "done" and facts.completion_id:
            return [_button(undo, callbacks.UNDO_DONE, item, facts.completion_id)]
        if line.state == "dropped":
            return [_button(undo, callbacks.UNDO_DROP, item)]
        if line.state == "snoozed":
            return [_button(undo, callbacks.UNDO_SNOOZE, item, facts.revision)]
        return []
    if line.kind == "ask":
        return [
            _button(say("keep"), callbacks.KEEP, item, facts.revision),
            _button(say("other_date"), callbacks.ASK_NEW_DATE, item, facts.revision),
            _button(say("drop"), callbacks.DROP, item),
        ]
    done_text = say("done") if alone else say("done_n", number=number)
    done = [_button(done_text, callbacks.DONE, item, facts.count)]
    if line.kind == "turn":
        anchor = facts.turn_anchor
        label = say("swap") if alone else say("swap_n", number=number)
        swap = [_button(label, callbacks.SWAP_TURN, item, anchor.toordinal())] if anchor else []
        return done + swap
    if not alone:
        return [*done, _button(say("more_n", number=number), callbacks.MORE, item)]
    return [
        *done,
        _snooze("hour", line, facts, callbacks.SNOOZE_HOUR),
        _snooze("tomorrow", line, facts, callbacks.SNOOZE_TOMORROW),
        _button(say("more"), callbacks.MORE, item),
    ]


def _check(
    message: Message,
    facts: Mapping[uuid.UUID, Facts],
    tick_counts: Mapping[uuid.UUID, int],
    check_days: Mapping[uuid.UUID, int],
) -> tuple[str, Keyboard]:
    titles = "\n".join(line.title for line in message.lines)
    text = f"{say('check_top')}\n{titles}\n\n{say('check_bottom')}"
    keyboard = []
    for line in message.lines:
        of_item = facts[line.item_id]
        day = check_days.get(line.item_id, of_item.closing)
        if day is None:
            raise ValueError("a check line has no closing day")
        if of_item.ticked:
            label = say("undo_named", title=line.title)
            keyboard.append([_button(label, callbacks.UNDO_TICK, line.outbox_id, line.item_id, day)])
        else:
            label = say("tick", title=line.title)
            count = tick_counts[line.item_id]
            keyboard.append([_button(label, callbacks.TICK, line.outbox_id, line.item_id, count, day)])
    return text, keyboard
