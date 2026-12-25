"""The words and buttons of the screens. Pure: the rows are read already.

A screen stores nothing: the list, its filter and its page travel in `callback_data`.
"""

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, tzinfo

from brain import callbacks, occurrences, replies
from brain.callbacks import pack
from brain.items import At
from brain.layout import Button, Keyboard, day_text, fits
from brain.texts import texts
from brain.views import Item

_TITLE_CHARS = 100
_NUMBERS_PER_ROW = 5
# The key of each list's name; `<key>_empty` says it has no rows.
_LIST_KEYS = {callbacks.TODAY_LIST: "today", callbacks.PENDING_LIST: "pending", callbacks.DONE_LIST: "done"}

# Every key a screen says, with its placeholders.
_KEYS = {
    "today": (), "pending": (), "done": (), "today_empty": (), "pending_empty": (), "done_empty": (),
    "page": ("title", "page", "pages"), "next": (), "previous": (), "line": ("number", "marks", "title", "date"),
    "overdue": (), "locked": (), "filtered": ("title", "name"), "done_mark": (), "dropped_mark": (),
    "closed_date": ("day",),
}  # fmt: skip
for _name, _placeholders in _KEYS.items():
    texts.declare(f"screen.{_name}", *_placeholders)


@dataclass(frozen=True)
class Page:
    number: int  # from 1
    total: int
    offset: int  # the rows of the pages before it


@dataclass(frozen=True)
class Filter:
    kind: str  # `callbacks.BY_CATEGORY`, `BY_PROJECT` or `BY_PERSON`
    id: uuid.UUID
    name: str | None = field(repr=False)  # None once the entry is gone


def page_of(requested: int, count: int, size: int) -> Page:
    """The page asked for among `count` rows; one past the end is the last."""
    total = max(1, math.ceil(count / size))
    number = min(requested, total)
    return Page(number, total, (number - 1) * size)


def say(name: str, /, **values: object) -> str:
    return texts.render(f"screen.{name}", **values)


def list_screen(
    kind: str,
    rows: Sequence[Item],
    page: Page,
    *,
    zone: tzinfo,
    today: date,
    filtered: Filter | None = None,
) -> tuple[str, Keyboard]:
    """One page of the list `kind`, its rows numbered from 1, a button for each number."""
    key = _LIST_KEYS[kind]
    title = say(key)
    if filtered and filtered.name is not None:
        title = say("filtered", title=title, name=filtered.name)
    if page.total > 1:
        title = say("page", title=title, page=page.number, pages=page.total)

    def text_with(title_chars: int) -> str:
        lines = [_row(number, item, title_chars, zone, today) for number, item in enumerate(rows, 1)]
        return "\n".join([title, "", *(lines or [say(f"{key}_empty")])])

    # Titles are cut shorter until the message fits: a row with a number button is never dropped.
    title_chars = _TITLE_CHARS
    while not fits(text := text_with(title_chars)) and title_chars > 1:
        title_chars -= 1

    where = (filtered.kind, filtered.id) if filtered else ("", "")
    numbers = [
        _button(str(number), callbacks.VIEW, item.id, kind, *where, page.number) for number, item in enumerate(rows, 1)
    ]
    keyboard = [numbers[start : start + _NUMBERS_PER_ROW] for start in range(0, len(numbers), _NUMBERS_PER_ROW)]
    moves = []
    if page.number > 1:
        moves.append(_button(say("previous"), callbacks.LIST, kind, *where, page.number - 1))
    if page.number < page.total:
        moves.append(_button(say("next"), callbacks.LIST, kind, *where, page.number + 1))
    return text, keyboard + ([moves] if moves else [])


def _button(text: str, code: str, *parts: uuid.UUID | int | str) -> Button:
    return {"text": text, "callback_data": pack(code, *parts)}


def _row(number: int, item: Item, title_chars: int, zone: tzinfo, today: date) -> str:
    if item.state == "open":
        marks = say("overdue") if item.overdue else ""
        date_words = _date_words(item, zone, today.year)
    else:
        marks = say("done_mark" if item.state == "done" else "dropped_mark")
        date_words = say("closed_date", day=day_text(item.closed_at.astimezone(zone).date(), today.year))
    if item.is_private:
        marks += say("locked")
    return say("line", number=number, marks=marks, title=_cut(item.title, title_chars), date=date_words)


def _cut(text: str, chars: int) -> str:
    """One line of at most `chars` characters."""
    line = " ".join(text.split())
    return line if len(line) <= chars else line[: chars - 1] + "…"


def _date_words(item: Item, zone: tzinfo, this_year: int) -> str:
    """The item's `due`, else `on`, else `start`, or nothing."""
    role = next((role for role in occurrences.ROLES if role in item.dates), None)
    if role is None:
        return ""
    dated = item.dates[role]
    if isinstance(dated, At):
        days = day_text(dated.instant.astimezone(zone).date(), this_year)
    elif dated.first == dated.last:
        days = day_text(dated.first, this_year)
    else:
        first, last = day_text(dated.first, this_year), day_text(dated.last, this_year)
        days = replies.say("range", first=first, last=last)
    word = replies.say({"due": "role_due", "on": "role_event", "start": "role_start"}[role])
    return say("closed_date", day=f"{word} {days}")
