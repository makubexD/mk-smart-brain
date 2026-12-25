"""The words and buttons of «Viaje». Pure: the trips are read already."""

import uuid
from collections.abc import Sequence
from datetime import date

from brain import callbacks, layout, screen_text
from brain import view_edit_text  # noqa: F401  declares «Quitar»
from brain.layout import Keyboard
from brain.screen_text import button
from brain.texts import texts
from brain.week_text import range_words

_NUMBERS_PER_ROW = 5

for _name in ("title", "none", "new", "change", "ask"):
    texts.declare(f"trip.{_name}")
texts.declare("trip.one", "days")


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
    keyboard = [
        [_trip_button(say("change"), callbacks.CHANGE_TRIP, trip_id)],
        [_trip_button(texts.render("edit.remove"), callbacks.REMOVE_TRIP, trip_id)],
        [_trip_button(screen_text.say("back"), callbacks.TRIP_LIST)],
    ]
    return say("one", days=range_words(first, last, this_year)), keyboard


def _trip_button(label: str, action: str, *values: uuid.UUID) -> layout.Button:
    return button(label, callbacks.TRIP, action, *values)
