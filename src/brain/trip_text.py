"""The words and buttons of «Viaje». Pure: the trips are read already."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

from brain import (
    callbacks,
    layout,
    screen_text,
    view_edit_text,  # noqa: F401  declares «Quitar»
)
from brain.layout import Keyboard
from brain.screen_text import button
from brain.texts import texts
from brain.week_text import month_day, range_words

_NUMBERS_PER_ROW = 5

_KEYS = ("title", "none", "new", "change", "ask", "review", "due_inside", "paused", "continues", "hint", "empty",
         "pause", "keep")  # fmt: skip
for _name in _KEYS:
    texts.declare(f"trip.{_name}")
texts.declare("trip.one", "days")
texts.declare("trip.confirm", "title", "day")

# The lists of the review, in the order they are shown.
DUE_INSIDE, PAUSED, CONTINUES = "due_inside", "paused", "continues"


@dataclass(frozen=True)
class Row:
    """An item of the review."""

    part: str
    item_id: uuid.UUID
    title: str = field(repr=False)
    due: tuple[date, date] | None


def say(name: str, **values: object) -> str:
    return texts.render(f"trip.{name}", **values)


def list_screen(trips: Sequence[tuple[date, date, uuid.UUID]], this_year: int) -> tuple[str, Keyboard]:
    """The coming trips, each as (first day, last day, id), and a number to open each."""
    lines, numbers = [say("title")], []
    for number, (first, last, trip_id) in enumerate(trips, 1):
        lines.append(f"{number}. {range_words(first, last, this_year)}")
        numbers.append(_trip_button(str(number), callbacks.SHOW_TRIP, trip_id))
    if not trips:
        lines.append(say("none"))
    keyboard = [
        *[numbers[start : start + _NUMBERS_PER_ROW] for start in range(0, len(numbers), _NUMBERS_PER_ROW)],
        [_trip_button(say("new"), callbacks.NEW_TRIP)],
        [button(screen_text.say("back"), callbacks.WEEK, callbacks.SHOW_WEEK)],
    ]
    return "\n".join(lines), keyboard


def trip_screen(first: date, last: date, trip_id: uuid.UUID, this_year: int) -> tuple[str, Keyboard]:
    review = _trip_button(say("review"), callbacks.REVIEW, trip_id, 1)
    keyboard = [
        [review, _trip_button(say("change"), callbacks.CHANGE_TRIP, trip_id)],
        [_trip_button(texts.render("edit.remove"), callbacks.REMOVE_TRIP, trip_id)],
        [_trip_button(screen_text.say("back"), callbacks.TRIP_LIST)],
    ]
    return say("one", days=range_words(first, last, this_year)), keyboard


def review_screen(
    first: date, last: date, trip_id: uuid.UUID, rows: Sequence[Row], page: screen_text.Page, this_year: int
) -> tuple[str, Keyboard]:
    """One page of what the trip does to the open items, its rows numbered from 1; a number changes one."""
    title = say("one", days=range_words(first, last, this_year))
    if page.total > 1:
        title = screen_text.say("page", title=title, page=page.number, pages=page.total)

    def text_with(title_chars: int) -> str:
        lines, part = [title], None
        for number, row in enumerate(rows, 1):
            if row.part != part:
                part = row.part
                lines += ["", say(part)]
            line = f"{number}. {screen_text.cut_title(row.title, title_chars)}"
            if part == DUE_INSIDE:
                first_due, last_due = row.due
                one_day = first_due == last_due
                due = month_day(last_due, this_year) if one_day else range_words(first_due, last_due, this_year)
                line += f" ({due})"
            lines.append(line)
        return "\n".join([*lines, "", say("hint" if rows else "empty")])

    numbers = [
        # A paused item is set to go on, another to pause.
        _trip_button(str(number), callbacks.SET_HOME, trip_id, row.item_id, int(row.part != PAUSED), page.number)
        for number, row in enumerate(rows, 1)
    ]
    keyboard = screen_text.in_rows(numbers)
    keyboard += screen_text.moves(page, callbacks.TRIP, callbacks.REVIEW, trip_id)
    keyboard.append([_trip_button(screen_text.say("back"), callbacks.SHOW_TRIP, trip_id)])
    return screen_text.longest_that_fits(text_with, screen_text.TITLE_CHARS), keyboard


def confirm_screen(
    trip_id: uuid.UUID, item_id: uuid.UUID, title: str, due_day: date, page: int, this_year: int
) -> tuple[str, Keyboard]:
    """Whether to pause an item that falls due."""
    title = screen_text.cut_title(title, screen_text.TITLE_CHARS)
    pause = _trip_button(say("pause"), callbacks.PAUSE, trip_id, item_id, due_day.toordinal(), page)
    keep = _trip_button(say("keep"), callbacks.REVIEW, trip_id, page)
    return say("confirm", title=title, day=layout.day_text(due_day, this_year)), [[pause, keep]]


def _trip_button(label: str, action: str, *values: uuid.UUID | int) -> layout.Button:
    return button(label, callbacks.TRIP, action, *values)
