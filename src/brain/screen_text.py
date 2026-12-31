"""The words and buttons of the screens. Pure: the rows are read already.

A screen stores nothing: the list, its filter and its page travel in `callback_data`.
"""

import math
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, tzinfo
from decimal import Decimal

from brain import callbacks, layout, occurrences, replies, shown_settings, view_edit_text, view_money_text
from brain.callbacks import pack
from brain.items import At, Day
from brain.layout import Button, Keyboard, day_text, fits
from brain.ledger import DIRECTIONS, Balance
from brain.lists import Entry
from brain.shown_settings import SETTING_KEYS
from brain.texts import texts
from brain.views import Item, View, is_dated_today

TITLE_CHARS = 100
PAGE_SIZE_KEY = shown_settings.PAGE_SIZE_KEY
_NUMBERS_PER_ROW = 5
# The key of each list's name; `<key>_empty` says it has no rows.
_LIST_KEYS = {callbacks.TODAY_LIST: "today", callbacks.PENDING_LIST: "pending", callbacks.DONE_LIST: "done"}

# What each filter narrows by; also the key of its button and title.
FILTER_NOUNS = {callbacks.BY_CATEGORY: "category", callbacks.BY_PROJECT: "project", callbacks.BY_PERSON: "person"}

# The most of a title, a note or a line of joined titles in an item's view.
_VIEW_CHARS = 500
_VIEW_CHARS_STEP = 20
_ROLE_WORDS = {"due": "role_due", "on": "role_event", "start": "role_start"}
# In the order of the command menu and the help; each has a `screen.menu_<name>` description.
COMMANDS = ("hoy", "pendientes", "hechos", "dinero", "guardado", "horario", "ajustes", "ayuda")
# The buttons under the text box: the key of each word and the command it runs.
_BOTTOM_WORDS = {"today": "hoy", "pending": "pendientes", "money": "dinero", "settings": "ajustes"}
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
    "date_before": ("day",),
    "group_overdue": (), "group_today": (), "group_other": (),
    "category": (), "project": (), "person": (), "all": (), "back": (), "no_entries": (),
    "view_owe": ("sum",), "view_owed": ("sum",), "view_held": ("sum",), "view_advance": ("sum",),
    "view_no_amount": ("direction",), "view_bill": ("direction",), "view_total": ("sum",), "role_owe": (),
    "role_owed": (), "role_counterparty": (), "role_from": (), "role_for": (), "role_with": (),
    "person_role": ("name", "role"), "next_reminder": ("day", "time"), "no_reminder": (), "note": ("text",),
    "links": ("titles",), "mentions": ("titles",), "done_on": ("day",), "dropped_on": ("day",),
    "money": (), "no_money": (), "owe": ("sums",), "owed": ("sums",), "advance": ("sums",), "no_amount": ("titles",),
    "unconfirmed": ("titles",), "unconfirmed_item": ("title", "sum"),
    "kept_for": ("name", "sum"), "kept_for_no_amount": ("name",),
    "title_money": (), "no_held": (), "held_line": ("number", "name", "sum"), "held_no_amount": ("number", "name"),
    "week": (), "sleep": ("when",), "work": ("when",), "lunch": ("when",), "free": (), "every_day": (),
    "weekdays": ("first", "last"), "hours": ("days", "start", "end"), "days": ("first", "last"),
    "days_off": ("days",), "work_days": ("days",), "trips": ("days",), "holiday": ("day", "name"),
    "settings": (), "setting_timezone": (), "yes": (), "no": (), "setting_line": ("number", "name", "value"),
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
    unconfirmed: bool = False  # the amount still waits for a tap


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
    title_chars: int,
    filtered: Filter | None = None,
) -> tuple[str, Keyboard]:
    """One page of the list `kind`, its rows numbered from 1, a button for each number."""
    key = _LIST_KEYS[kind]
    title = say(key)
    if filtered and filtered.name is not None:
        title = say("filtered", title=title, name=filtered.name)
    if page.total > 1:
        title = say("page", title=title, page=page.number, pages=page.total)

    # Only «Hoy» is grouped; its rows come already ordered by group.
    grouped = kind == callbacks.TODAY_LIST
    groups = [_group(item, zone, today) if grouped else None for item in rows]

    def text_with(chars: int) -> str:
        lines, last = [], None
        for number, (item, group) in enumerate(zip(rows, groups, strict=True), 1):
            if group != last:
                # The title already says «Hoy»: its group needs a heading only under another one.
                if lines or group != "today":
                    lines += ([""] if lines else []) + [say(f"group_{group}")]
                last = group
            lines.append(_row(number, item, chars, zone, today, group))
        return "\n".join([title, "", *(lines or [say(f"{key}_empty")])])

    # Titles are cut shorter until the message fits: a row with a number button is never dropped.
    text = longest_that_fits(text_with, title_chars)

    where = (filtered.kind, filtered.id) if filtered else ("", "")
    keyboard = _numbers([item.id for item in rows], kind, *where, page.number)
    keyboard += moves(page, callbacks.LIST, kind, *where)
    if kind == callbacks.PENDING_LIST:
        row = [button(say(noun), callbacks.FILTERS, by, 1) for by, noun in FILTER_NOUNS.items()]
        if filtered:
            row.append(button(say("all"), callbacks.LIST, kind, "", "", 1))
        keyboard.append(row)
    return text, keyboard


def _numbers(item_ids: Sequence[uuid.UUID], *place: uuid.UUID | int | str) -> Keyboard:
    """A button for each numbered row, that opens its item; `place` is where its «Volver» returns."""
    numbers = [button(str(number), callbacks.VIEW, item_id, *place) for number, item_id in enumerate(item_ids, 1)]
    return in_rows(numbers)


def in_rows(numbers: list[Button]) -> Keyboard:
    """The number buttons of a screen, as many to a row as fit."""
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
        [button(cut_title(entry.name, TITLE_CHARS), callbacks.LIST, callbacks.PENDING_LIST, by, entry.id, 1)]
        for entry in entries
    ]
    keyboard += moves(page, callbacks.FILTERS, by)
    keyboard.append([button(say("back"), callbacks.LIST, callbacks.PENDING_LIST, "", "", 1)])
    return text, keyboard


def item_screen(
    view: View,
    *,
    balance: Balance | None,
    pace: tuple[int, str] | None,
    repeat: tuple[int, str, int | None, str] | None,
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
        every, unit, up_to, _ = repeat
        details.append(replies.say("repeat", words=replies.every_words({"every": every, "unit": unit, "up_to": up_to})))
    if pace:
        every, unit = pace
        details.append(replies.say("pace", words=replies.every_words({"every": every, "unit": unit, "up_to": None})))
    details += _rule_lines(item, moment, needs_home, on_ignore, turn_days, awaited_title)
    details.append(_state_line(item, reminder, zone, this_year))

    def text_with(chars: int) -> str:
        more = []
        if item.note:
            more.append(say("note", text=clip(item.note, chars)))
        for key, others in (("links", view.links), ("mentions", view.mentions)):
            if others:
                more.append(cut_title(say(key, titles=", ".join(other.title for other in others)), chars))
        return "\n".join([cut_title(item.title, chars), *details, *(["", *more] if more else [])])

    chars = _VIEW_CHARS
    while not fits(text := text_with(chars)) and chars > _VIEW_CHARS_STEP:
        chars -= _VIEW_CHARS_STEP
    # Only very many people get here: their lines are not cut one by one.
    while not fits(text):
        text = clip(text, len(text) * 9 // 10)
    if item.state == "done":
        # The latest done not undone yet.
        undo = next((done.id for done in reversed(view.completions) if done.undone_at is None), None)
    keyboard = view_edit_text.actions(
        item.id,
        item.state,
        done_count,
        undo,
        undo_snooze=undo_snooze,
        skip_day=skip_day,
        turn_anchor=turn_anchor,
        money=money,
        held=direction == "held",
    )
    # An open item has its history in the menu of «Dinero».
    if item.state != "open" and balance is not None:
        keyboard.append([view_money_text.history_button(item.id)])
    keyboard.append([button(say("back"), callbacks.LIST, *place)])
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


def money_screen(
    sums: Mapping[tuple[str, str], Decimal],
    unknown_titles: Sequence[str],
    unconfirmed: Sequence[tuple[str, str]] = (),
    held: Sequence[Held] = (),
) -> str:
    """What is owed, to the user or by them. `sums` is by direction and currency, with nothing held.

    `unconfirmed` is (title, sum) of the amounts that wait for a tap. `held` is listed below, never added up.
    """
    kept = _kept_lines(held)
    if not sums and not unknown_titles and not unconfirmed and not kept:
        return "\n".join([say("money"), say("no_money")])
    by_direction: dict[str, list[str]] = {}
    for (direction, currency), amount in sorted(sums.items(), key=_money_order):
        by_direction.setdefault(direction, []).append(replies.money_text(amount, currency))
    lines = [say(direction, sums=", ".join(words)) for direction, words in by_direction.items()]
    head = "\n".join([say("money"), *lines])
    if not unknown_titles and not unconfirmed:
        return head + _kept_block(head, kept)
    missing = [" ".join(title.split()) for title in unknown_titles]
    if unconfirmed:
        waiting = [(" ".join(title.split()), total) for title, total in unconfirmed]
        return _with_unconfirmed(head, waiting, missing, kept)
    titles = ", ".join(missing)
    tail = _kept_block("\n".join([head, say("no_amount", titles="…")]), kept)

    def text_with(chars: int) -> str:
        return "\n".join([head, say("no_amount", titles=clip(titles, chars))]) + tail

    # The line is cut inside itself, so it never disappears.
    return longest_that_fits(text_with, min(len(titles), layout.MAX_TEXT_UTF16_UNITS))


def _kept_lines(held: Sequence[Held]) -> list[str]:
    """A line per row of money kept, leaving out an amount of zero."""
    # Rendered once each: each `say` reads the words file.
    known = say("kept_for", name="{name}", sum="{sum}")
    unknown = say("kept_for_no_amount", name="{name}")
    lines = []
    for row in held:
        name = cut_title(row.name, TITLE_CHARS)
        if row.amount is None:
            lines.append(unknown.format(name=name))
        elif row.amount:
            lines.append(known.format(name=name, sum=_held_sum(row)))
    return lines


def _held_sum(row: Held) -> str:
    total = replies.money_text(row.amount, row.currency)
    return replies.say("unconfirmed", line=total) if row.unconfirmed else total


def _kept_block(above: str, lines: list[str]) -> str:
    """The lines that fit under `above`, each after a line break; «…» takes the place of the rest."""
    if not lines:
        return ""

    def text_with(count: int) -> str:
        return "\n".join([above, *lines[:count], *(["…"] if count < len(lines) else [])])

    return longest_that_fits(text_with, len(lines))[len(above) :]


def _with_unconfirmed(head: str, unconfirmed: list[tuple[str, str]], missing: list[str], kept: list[str]) -> str:
    """Every title of both lines cut to one length. Entries are left out, whole, only when the shortest do not fit."""
    # Rendered once: each `say` reads the words file.
    entry = say("unconfirmed_item", title="{title}", sum="{sum}")

    def text_with(chars: int, count: int) -> str:
        waiting = [entry.format(title=clip(title, chars), sum=total) for title, total in unconfirmed[:count]]
        others = [clip(title, chars) for title in missing[:count]]
        lines = [head]
        for key, shown, every in (("unconfirmed", waiting, unconfirmed), ("no_amount", others, missing)):
            if every:
                lines.append(say(key, titles=", ".join(shown + ["…"] * (len(shown) < len(every)))))
        return "\n".join(lines) + tail

    # Room for the money kept is taken before the titles get any more than the least.
    tail = ""
    tail = _kept_block(text_with(1, 1), kept)
    most = max(len(unconfirmed), len(missing))
    if not fits(text_with(1, most)):
        return longest_that_fits(lambda count: text_with(1, count), most)
    longest = max(len(title) for title in [*missing, *(title for title, _ in unconfirmed)])
    return longest_that_fits(lambda chars: text_with(chars, most), min(longest, layout.MAX_TEXT_UTF16_UNITS))


def held_screen(rows: Sequence[Held], page: Page) -> tuple[str, Keyboard]:
    """One page of the money kept for others, its rows numbered from 1, a button for each number."""
    title = say("title_money")
    if page.total > 1:
        title = say("page", title=title, page=page.number, pages=page.total)

    def line(number: int, row: Held, name_chars: int) -> str:
        name = cut_title(row.name, name_chars)
        if row.amount is None:
            return say("held_no_amount", number=number, name=name)
        return say("held_line", number=number, name=name, sum=_held_sum(row))

    def text_with(name_chars: int) -> str:
        lines = [line(number, row, name_chars) for number, row in enumerate(rows, 1)]
        return "\n".join([title, *(lines or [say("no_held")])])

    text = longest_that_fits(text_with, TITLE_CHARS)
    keyboard = _numbers([row.item_id for row in rows], callbacks.HELD_LIST, "", "", page.number)
    moving = moves(page, callbacks.LIST, callbacks.HELD_LIST, "", "")
    return text, [*keyboard, *moving, view_money_text.new_held()]


def clock_text(moment: time) -> str:
    return f"{moment.hour}:{moment.minute:02d}"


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
        row.append(button(say("previous"), code, *parts, page.number - 1))
    if page.number < page.total:
        row.append(button(say("next"), code, *parts, page.number + 1))
    return [row] if row else []


def button(text: str, code: str, *parts: uuid.UUID | int | str) -> Button:
    return {"text": text, "callback_data": pack(code, *parts)}


def _group(item: Item, zone: tzinfo, today: date) -> str:
    if item.overdue:
        return "overdue"
    return "today" if is_dated_today(item, zone, today) else "other"


def _row(number: int, item: Item, title_chars: int, zone: tzinfo, today: date, group: str | None) -> str:
    """A row of a list. Under a heading of «Hoy» it has no «overdue» mark, and no date under «today»."""
    if item.state == "open":
        marks = say("overdue") if item.overdue and group is None else ""
        date_words = "" if group == "today" else _date_words(item, zone, today.year)
    else:
        marks = say("done_mark" if item.state == "done" else "dropped_mark")
        date_words = say("date_before", day=day_text(item.closed_at.astimezone(zone).date(), today.year))
    if item.is_private:
        marks += say("locked")
    return say("line", number=number, marks=marks, title=cut_words(item.title, title_chars), date=date_words)


def longest_that_fits(text_with: Callable[[int], str], most: int) -> str:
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


def cut_title(text: str, chars: int) -> str:
    """One line of at most `chars` characters."""
    return clip(" ".join(text.split()), chars)


def cut_words(text: str, chars: int) -> str:
    """One line of at most `chars` characters, cut after a whole word when there is one."""
    line = " ".join(text.split())
    if len(line) <= chars:
        return line
    head = line[: chars - 1]
    if line[chars - 1] != " " and " " in head:
        head = head.rsplit(" ", 1)[0]
    return head.rstrip(" ,;:.") + "…"


def clip(text: str, chars: int) -> str:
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
    return say("date_before", day=_days(item.dates[role], zone, this_year))
