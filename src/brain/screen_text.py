"""The words and buttons of the screens. Pure: the rows are read already.

A screen stores nothing: the list, its filter and its page travel in `callback_data`.
"""

import math
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, tzinfo
from decimal import Decimal

from brain import callbacks, layout, occurrences, replies, schedule, view_edit_text, view_money_text
from brain.callbacks import pack
from brain.items import At, Day
from brain.layout import Button, Keyboard, day_text, fits
from brain.ledger import DIRECTIONS, Balance
from brain.lists import Entry
from brain.texts import texts
from brain.views import Item, View

_TITLE_CHARS = 100
# The setting with the rows of a page, of a list or of a history.
PAGE_SIZE_KEY = "list_page_size"
_NUMBERS_PER_ROW = 5
# The key of each list's name; `<key>_empty` says it has no rows.
_LIST_KEYS = {callbacks.TODAY_LIST: "today", callbacks.PENDING_LIST: "pending", callbacks.DONE_LIST: "done"}

# What each filter narrows by; also the key of its button and title.
FILTER_NOUNS = {callbacks.BY_CATEGORY: "category", callbacks.BY_PROJECT: "project", callbacks.BY_PERSON: "person"}

# The most of a title, a note or a line of joined titles in an item's view.
_VIEW_CHARS = 500
_VIEW_CHARS_STEP = 20
_ROLE_WORDS = {"due": "role_due", "on": "role_event", "start": "role_start"}
# In the order `/ajustes` lists them; each needs a `screen.setting_<key>` name.
SETTING_KEYS = (
    PAGE_SIZE_KEY, "default_currency", "due_lead_days", "undated_every_days", "ask_after_days", "ask_again_days",
    "escalate_after_days", "escalate_every_hours", "snooze_short_minutes", "snooze_limit", "morning_check",
    "lunch_is_personal", "urgent_at_lunch", "late_after_minutes", "group_max_items", "line_max_chars",
    "default_country_code",
)  # fmt: skip
_EVERY_DAY = (1, 2, 3, 4, 5, 6, 7)
# In the order of the command menu and the help; each has a `screen.menu_<name>` description.
COMMANDS = ("hoy", "pendientes", "hechos", "dinero", "guardado", "horario", "ajustes", "ayuda")
# The buttons under the text box: the key of each word and the command it runs.
_BOTTOM_WORDS = {"today": "hoy", "pending": "pendientes", "money": "dinero", "settings": "ajustes"}
# Fewer consecutive weekdays than this are named one by one.
_SHORTEST_RUN = 3
# What the counterparty is to the user, by the direction of the money.
_COUNTERPARTY_KEYS = {"owe": "role_owe", "owed": "role_owed"}

for _name in ("urgent", "private"):
    texts.declare(f"edit.view_{_name}")
for _name in ("moment", "trip", "ignore"):
    texts.declare(f"edit.view_{_name}", "value")
texts.declare("edit.view_turns", "days")
texts.declare("edit.view_wait", "title")
# Every key a screen says, with its placeholders.
_KEYS = {
    "today": (), "pending": (), "done": (), "today_empty": (), "pending_empty": (), "done_empty": (),
    "page": ("title", "page", "pages"), "next": (), "previous": (), "line": ("number", "marks", "title", "date"),
    "overdue": (), "locked": (), "filtered": ("title", "name"), "done_mark": (), "dropped_mark": (),
    "closed_date": ("day",), "category": (), "project": (), "person": (), "all": (), "back": (), "no_entries": (),
    "view_owe": ("sum",), "view_owed": ("sum",), "view_held": ("sum",), "view_advance": ("sum",),
    "view_no_amount": ("direction",), "view_bill": ("direction",), "view_total": ("sum",), "role_owe": (),
    "role_owed": (), "role_counterparty": (), "role_from": (), "role_for": (), "role_with": (),
    "person_role": ("name", "role"), "next_reminder": ("day", "time"), "no_reminder": (), "note": ("text",),
    "links": ("titles",), "mentions": ("titles",), "done_on": ("day",), "dropped_on": ("day",),
    "money": (), "no_money": (), "owe": ("sums",), "owed": ("sums",), "advance": ("sums",), "no_amount": ("titles",),
    "title_money": (), "no_held": (), "held_line": ("number", "name", "sum"), "held_no_amount": ("number", "name"),
    "week": (), "sleep": ("when",), "work": ("when",), "lunch": ("when",), "free": (), "every_day": (),
    "weekdays": ("first", "last"), "hours": ("days", "start", "end"), "days": ("first", "last"),
    "days_off": ("days",), "work_days": ("days",), "trips": ("days",), "holiday": ("day", "name"),
    "settings": (), "timezone": ("zone",), "yes": (), "no": (), "setting_line": ("name", "value"),
    **{f"setting_{key}": () for key in SETTING_KEYS},
    "help_line": ("command", "description"), **{f"menu_{name}": () for name in COMMANDS},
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


@dataclass(frozen=True)
class Held:
    """What one item keeps: its person's money in one currency, or the money of an item that names nobody."""

    item_id: uuid.UUID
    name: str = field(repr=False)  # the person's, else the item's title
    currency: str
    amount: Decimal | None = field(repr=False)  # None when it is unknown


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
    text = _longest_that_fits(text_with, _TITLE_CHARS)

    where = (filtered.kind, filtered.id) if filtered else ("", "")
    keyboard = _numbers([item.id for item in rows], kind, *where, page.number)
    keyboard += moves(page, callbacks.LIST, kind, *where)
    if kind == callbacks.PENDING_LIST:
        row = [_button(say(noun), callbacks.FILTERS, by, 1) for by, noun in FILTER_NOUNS.items()]
        if filtered:
            row.append(_button(say("all"), callbacks.LIST, kind, "", "", 1))
        keyboard.append(row)
    return text, keyboard


def _numbers(item_ids: Sequence[uuid.UUID], *place: uuid.UUID | int | str) -> Keyboard:
    """A button for each numbered row, that opens its item; `place` is where its «Volver» returns."""
    numbers = [_button(str(number), callbacks.VIEW, item_id, *place) for number, item_id in enumerate(item_ids, 1)]
    return [numbers[start : start + _NUMBERS_PER_ROW] for start in range(0, len(numbers), _NUMBERS_PER_ROW)]


def role_name(role: str, direction: str | None) -> str:
    """What a person of the item is to it. `direction` is that of its money, if it has any."""
    key = _COUNTERPARTY_KEYS.get(direction, "role_counterparty") if role == "counterparty" else f"role_{role}"
    return say(key)


def filter_screen(by: str, entries: Sequence[Entry], page: Page) -> tuple[str, Keyboard]:
    """What to filter `/pendientes` by: one page of the entries of the kind `by`, a button each."""
    title = say(FILTER_NOUNS[by])
    if page.total > 1:
        title = say("page", title=title, page=page.number, pages=page.total)
    text = title if entries else f"{title}\n\n{say('no_entries')}"
    keyboard = [
        [_button(_cut(entry.name, _TITLE_CHARS), callbacks.LIST, callbacks.PENDING_LIST, by, entry.id, 1)]
        for entry in entries
    ]
    keyboard += moves(page, callbacks.FILTERS, by)
    keyboard.append([_button(say("back"), callbacks.LIST, callbacks.PENDING_LIST, "", "", 1)])
    return text, keyboard


def item_screen(
    view: View,
    *,
    balance: Balance | None,
    pace: tuple[int, str] | None,
    repeat: tuple[int, str, int | None] | None,
    reminder: datetime | None,
    overdue: bool,
    zone: tzinfo,
    this_year: int,
    place: Sequence[str],
    done_count: int = 0,
    undo: uuid.UUID | None = None,
    undo_snooze: int | None = None,
    skip_day: date | None = None,
    turn_anchor: date | None = None,
    moment: str | None = None,
    needs_home: bool | None = None,
    on_ignore: str = "ask",
    turn_days: int | None = None,
    awaited_title: str | None = None,
    money: bool = False,
) -> tuple[str, Keyboard]:
    """An item's view. A part with nothing to show has no line.

    `reminder` is the next one of an open item; `place` is the list, filter and page to go back to; `done_count` and
    what follows are of its buttons, as `view_edit_text.actions` takes them.
    """
    item = view.item
    details = _date_lines(item, overdue, zone, this_year)
    if view.category:
        details.append(replies.say("category", name=view.category.name))
    if view.project:
        details.append(replies.say("project", name=view.project.name))
    direction = balance.direction if balance else None
    for person, role in view.people:
        named = say("person_role", name=person.name, role=role_name(role, direction))
        details.append(replies.say("person", name=named))
    details += _money_lines(balance, item.state, bill=repeat is not None)
    if repeat:
        every, unit, up_to = repeat
        details.append(replies.say("repeat", words=replies.every_words({"every": every, "unit": unit, "up_to": up_to})))
    if pace:
        every, unit = pace
        details.append(replies.say("pace", words=replies.every_words({"every": every, "unit": unit, "up_to": None})))
    details += _rule_lines(item, moment, needs_home, on_ignore, turn_days, awaited_title)
    details.append(_state_line(item, reminder, zone, this_year))

    def text_with(chars: int) -> str:
        more = []
        if item.note:
            more.append(say("note", text=_clip(item.note, chars)))
        for key, others in (("links", view.links), ("mentions", view.mentions)):
            if others:
                more.append(_cut(say(key, titles=", ".join(other.title for other in others)), chars))
        return "\n".join([_cut(item.title, chars), *details, *(["", *more] if more else [])])

    chars = _VIEW_CHARS
    while not fits(text := text_with(chars)) and chars > _VIEW_CHARS_STEP:
        chars -= _VIEW_CHARS_STEP
    # Only very many people get here: their lines are not cut one by one.
    while not fits(text):
        text = _clip(text, len(text) * 9 // 10)
    if item.state == "done":
        # The latest done not undone yet.
        undo = next((done.id for done in reversed(view.completions) if done.undone_at is None), None)
    keyboard = view_edit_text.actions(
        item.id, item.state, done_count, undo, undo_snooze=undo_snooze, skip_day=skip_day, turn_anchor=turn_anchor,
        money=money, held=direction == "held",
    )
    # An open item has its history in the menu of «Dinero».
    if item.state != "open" and balance is not None:
        keyboard.append([view_money_text.history_button(item.id)])
    keyboard.append([_button(say("back"), callbacks.LIST, *place)])
    return text, keyboard


def bottom_keyboard() -> dict:
    row = [{"text": say(key)} for key in _BOTTOM_WORDS]
    return {"keyboard": [row], "is_persistent": True, "resize_keyboard": True}


def bottom_command(text: str) -> str | None:
    """The command of a bottom button's word, typed exactly as written on it."""
    return next((name for key, name in _BOTTOM_WORDS.items() if text.strip() == say(key)), None)


def command_menu() -> list[dict[str, str]]:
    """As `setMyCommands` takes it."""
    return [{"command": name, "description": say(f"menu_{name}")} for name in COMMANDS]


def help_screen() -> str:
    lines = [say("help_line", command=name, description=say(f"menu_{name}")) for name in COMMANDS]
    return "\n".join([layout.say("help"), "", *lines])


def money_screen(sums: Mapping[tuple[str, str], Decimal], unknown_titles: Sequence[str]) -> str:
    """What is owed, to the user or by them. `sums` is by direction and currency, with nothing held."""
    if not sums and not unknown_titles:
        return "\n".join([say("money"), say("no_money")])
    by_direction: dict[str, list[str]] = {}
    for (direction, currency), amount in sorted(sums.items(), key=_money_order):
        by_direction.setdefault(direction, []).append(replies.money_text(amount, currency))
    lines = [say(direction, sums=", ".join(words)) for direction, words in by_direction.items()]
    head = "\n".join([say("money"), *lines])
    if not unknown_titles:
        return head
    titles = ", ".join(" ".join(title.split()) for title in unknown_titles)

    def text_with(chars: int) -> str:
        return "\n".join([head, say("no_amount", titles=_clip(titles, chars))])

    # The line is cut inside itself, so it never disappears.
    return _longest_that_fits(text_with, min(len(titles), layout.MAX_TEXT_UTF16_UNITS))


def held_screen(rows: Sequence[Held], page: Page) -> tuple[str, Keyboard]:
    """One page of the money kept for others, its rows numbered from 1, a button for each number."""
    title = say("title_money")
    if page.total > 1:
        title = say("page", title=title, page=page.number, pages=page.total)

    def line(number: int, row: Held, name_chars: int) -> str:
        name = _cut(row.name, name_chars)
        if row.amount is None:
            return say("held_no_amount", number=number, name=name)
        return say("held_line", number=number, name=name, sum=replies.money_text(row.amount, row.currency))

    def text_with(name_chars: int) -> str:
        lines = [line(number, row, name_chars) for number, row in enumerate(rows, 1)]
        return "\n".join([title, *(lines or [say("no_held")])])

    text = _longest_that_fits(text_with, _TITLE_CHARS)
    keyboard = _numbers([row.item_id for row in rows], callbacks.HELD_LIST, "", "", page.number)
    moving = moves(page, callbacks.LIST, callbacks.HELD_LIST, "", "")
    return text, [*keyboard, *moving, view_money_text.new_held()]


def week_screen(
    blocks: Sequence[schedule.Block],
    *,
    days_off: Sequence[tuple[date, date]],
    work_days: Sequence[tuple[date, date]],
    trips: Sequence[tuple[date, date]],
    holiday: tuple[date, str] | None,
    this_year: int,
) -> str:
    """The week and what is coming. A part with nothing to show has no line; ranges are (first, last) days."""
    weekdays_of: dict[tuple[str, time, time], set[int]] = {}
    for block in blocks:
        weekdays_of.setdefault((block.kind, block.starts, block.ends), set()).update(block.weekdays)
    lines = [say("week")]
    for (kind, starts, ends), weekdays in weekdays_of.items():
        when = say("hours", days=_weekday_words(sorted(weekdays)), start=_clock(starts), end=_clock(ends))
        lines.append(say(kind, when=when))
    lines.append(say("free"))
    coming = []
    for key, ranges in (("days_off", days_off), ("work_days", work_days), ("trips", trips)):
        if ranges:
            coming.append(say(key, days=", ".join(_range_words(first, last, this_year) for first, last in ranges)))
    if holiday:
        day, name = holiday
        coming.append(say("holiday", day=day_text(day, this_year), name=name))
    text = "\n".join([*lines, *(["", *coming] if coming else [])])
    while not fits(text):
        text = _clip(text, len(text) * 9 // 10)
    return text


def settings_screen(zone: str, values: Sequence[tuple[str, object]]) -> str:
    """The time zone and each (key, value) of `values`, in the order of `SETTING_KEYS`."""
    lines = [say("settings"), say("timezone", zone=zone)]
    for key, value in sorted(values, key=lambda pair: SETTING_KEYS.index(pair[0])):
        lines.append(say("setting_line", name=say(f"setting_{key}"), value=_value_words(value)))
    return "\n".join(lines)


def _value_words(value: object) -> str:
    if isinstance(value, bool):
        return say("yes" if value else "no")
    if isinstance(value, time):
        return _clock(value)
    return str(value)


def _clock(moment: time) -> str:
    return f"{moment.hour}:{moment.minute:02d}"


def _weekday_words(weekdays: Sequence[int]) -> str:
    """Of ISO weekdays in order: «todos los días», «lun a vie», «lun, mié»."""
    if tuple(weekdays) == _EVERY_DAY:
        return say("every_day")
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
            words.append(say("weekdays", first=names[run[0] - 1], last=names[run[-1] - 1]))
    return ", ".join(words)


def _range_words(first: date, last: date, this_year: int) -> str:
    """One day as «lun 8 feb»; more as «10 al 15 mar» or «28 mar al 2 abr», with no weekday."""
    if first == last:
        return day_text(first, this_year)
    months = layout.say("months").split()

    def month_of(day: date) -> str:
        words = f"{day.day} {months[day.month - 1]}"
        return words if day.year == this_year else f"{words} {day.year}"

    same_month = (first.year, first.month) == (last.year, last.month)
    return say("days", first=str(first.day) if same_month else month_of(first), last=month_of(last))


def _money_order(entry: tuple[tuple[str, str], Decimal]) -> tuple[int, str]:
    direction, currency = entry[0]
    return DIRECTIONS.index(direction), currency


def _date_lines(item: Item, overdue: bool, zone: tzinfo, this_year: int) -> list[str]:
    lines = []
    for role in occurrences.ROLES:
        if role not in item.dates:
            continue
        dated = item.dates[role]
        days = _days(dated, zone, this_year)
        if isinstance(dated, At):
            days = f"{days} {dated.instant.astimezone(zone):%H:%M}"
        line = replies.say("date", role=replies.say(_ROLE_WORDS[role]), day=days)
        lines.append(say("overdue") + line if overdue and role == "due" else line)
    return lines


def _rule_lines(
    item: Item,
    moment: str | None,
    needs_home: bool | None,
    on_ignore: str,
    turn_days: int | None,
    awaited_title: str | None,
) -> list[str]:
    """A line for each thing the menus set away from its default."""
    lines = []
    if item.urgent:
        lines.append(texts.render("edit.view_urgent"))
    if item.is_private:
        lines.append(texts.render("edit.view_private"))
    # No moment means `free`.
    if moment not in (None, "free"):
        lines.append(texts.render("edit.view_moment", value=texts.render(f"edit.moment_{moment}")))
    if needs_home:
        lines.append(texts.render("edit.view_trip", value=texts.render("edit.trip_pauses")))
    if on_ignore != "ask":
        lines.append(texts.render("edit.view_ignore", value=texts.render(f"edit.ignore_{on_ignore}")))
    if turn_days:
        lines.append(texts.render("edit.view_turns", days=turn_days))
    if awaited_title:
        lines.append(texts.render("edit.view_wait", title=awaited_title))
    return lines


def _money_lines(balance: Balance | None, state: str, *, bill: bool) -> list[str]:
    if balance is None:
        return []
    direction = replies.say(f"direction_{balance.direction}")
    # A repeating bill has no balance: each payment closes one month of it.
    if bill:
        lines = [say("view_bill", direction=direction)]
        if balance.usual_amount is not None:
            usual = replies.money_text(balance.usual_amount, balance.currency)
            lines.append(view_money_text.say("usual_line", sum=usual))
        return lines
    if state != "open" and not balance.outstanding:
        return []
    if balance.missing:
        lines = [say("view_no_amount", direction=direction)]
    else:
        lines = [say(f"view_{balance.direction}", sum=replies.money_text(balance.outstanding, balance.currency))]
    if balance.agreed_total is not None:
        lines.append(say("view_total", sum=replies.money_text(balance.agreed_total, balance.currency)))
    return lines


def _state_line(item: Item, reminder: datetime | None, zone: tzinfo, this_year: int) -> str:
    if item.state != "open":
        key = "done_on" if item.state == "done" else "dropped_on"
        return say(key, day=day_text(item.closed_at.astimezone(zone).date(), this_year))
    if reminder is None:
        return say("no_reminder")
    local = reminder.astimezone(zone)
    return say("next_reminder", day=day_text(local.date(), this_year), time=f"{local:%H:%M}")


def moves(page: Page, code: str, *parts: uuid.UUID | str) -> Keyboard:
    """The row to the pages around this one, if there are any."""
    row = []
    if page.number > 1:
        row.append(_button(say("previous"), code, *parts, page.number - 1))
    if page.number < page.total:
        row.append(_button(say("next"), code, *parts, page.number + 1))
    return [row] if row else []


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


def _longest_that_fits(text_with: Callable[[int], str], most: int) -> str:
    """The text of the longest cut, from 1 to `most` characters, that fits in a message.

    Searched by halves: each try renders the text, and one character at a time is too slow.
    """
    text = text_with(most)
    if fits(text):
        return text
    low, high = 1, most - 1
    while low < high:
        middle = (low + high + 1) // 2
        if fits(text_with(middle)):
            low = middle
        else:
            high = middle - 1
    return text_with(low)


def _cut(text: str, chars: int) -> str:
    """One line of at most `chars` characters."""
    return _clip(" ".join(text.split()), chars)


def _clip(text: str, chars: int) -> str:
    return text if len(text) <= chars else text[: chars - 1] + "…"


def _days(dated: Day | At, zone: tzinfo, this_year: int) -> str:
    """The day or days of a date; a moment gives its day."""
    if isinstance(dated, At):
        return day_text(dated.instant.astimezone(zone).date(), this_year)
    if dated.first == dated.last:
        return day_text(dated.first, this_year)
    first, last = day_text(dated.first, this_year), day_text(dated.last, this_year)
    return replies.say("range", first=first, last=last)


def _date_words(item: Item, zone: tzinfo, this_year: int) -> str:
    """The item's `due`, else `on`, else `start`, or nothing."""
    role = next((role for role in occurrences.ROLES if role in item.dates), None)
    if role is None:
        return ""
    word = replies.say(_ROLE_WORDS[role])
    return say("closed_date", day=f"{word} {_days(item.dates[role], zone, this_year)}")
