"""The buttons of an item's view. Pure: every button has the code `VIEW_ACT`, or `VIEW` to draw the view again."""

import uuid
from collections.abc import Collection, Mapping, Sequence
from datetime import date

from brain import availability, callbacks, layout
from brain.lists import Entry
from brain.texts import texts

for _name in ("urgent", "private", "moment", "trip"):
    texts.declare(f"edit.{_name}", "value")
for _name in ("marked", "marked_remove"):
    texts.declare(f"edit.{_name}", "name")
for _name in (
    "date", "due", "on", "start", "change", "people", "new", "snooze", "title", "note", "remove",
    "trip_pauses", "trip_goes_on", "trip_unknown", "reminders", "pace", "repeat", "ignore", "normal", "no_repeat",
    "from_date", "from_done", "ignore_ask", "ignore_never", "ignore_escalate",
    "link", "turns", "wait", "no_turns", "no_wait",
):  # fmt: skip
    texts.declare(f"edit.{_name}")
for _name in availability.MOMENTS:
    texts.declare(f"edit.moment_{_name}")
_TRIPS = {True: "trip_pauses", False: "trip_goes_on", None: "trip_unknown"}
# What a picker sets, by the letter its buttons carry. A question for a new name keeps it as its subject.
FIELDS = {
    "c": "category", "j": "project",
    "o": "person_counterparty", "w": "person_with", "f": "person_for", "r": "person_from",
}  # fmt: skip
CODES = {field: code for code, field in FIELDS.items()}
_CHOICES_PER_ROW = 3
_PEOPLE_ROWS = (("counterparty", "with"), ("for", "from"))
# The snoozes of the menu: the choice as `follow_up` names it, the button's text and its code.
_SNOOZES = (
    ("hour", "hour", callbacks.SNOOZE_HOUR),
    ("later", "later", callbacks.SNOOZE_LATER),
    ("tomorrow", "tomorrow", callbacks.SNOOZE_TOMORROW),
)


def actions(
    item_id: uuid.UUID,
    state: str,
    done_count: int,
    undo: uuid.UUID | None,
    *,
    undo_snooze: int | None = None,
    skip_day: date | None = None,
    turn_anchor: date | None = None,
    money: bool = False,
    held: bool = False,
) -> layout.Keyboard:
    """What can be done to the item as it is. `done_count` goes with «✓ Hecho», so that a double tap has one effect.
    `undo` is the completion that «Deshacer» takes back and `undo_snooze` the revision of the snooze it takes back.
    `skip_day` is the occurrence that can be skipped, `turn_anchor` the turns that can be swapped. `money` is whether
    the item can have a money record, and `held`
    whether it keeps someone's money, which is closed and not done.
    """
    if state == "dropped":
        return [[_button("undo", item_id, callbacks.UNDO_DROP)]]
    rows = []
    if state == "open":
        if held:
            done = _named(texts.render("money.close"), item_id, callbacks.DONE, done_count)
        else:
            done = _button("done", item_id, callbacks.DONE, done_count)
        snooze = _named(_say("snooze"), item_id, callbacks.SNOOZE_MENU)
        rows.append([done, snooze, _button("drop", item_id, callbacks.DROP)])
        date_button = _named(_say("date"), item_id, callbacks.DATE_MENU)
        remind_button = _named(_say("reminders"), item_id, callbacks.REMIND_MENU)
        changes = [_button("edit", item_id, callbacks.EDIT_MENU), date_button, remind_button]
        if money:
            changes.append(_named(texts.render("screen.money"), item_id, callbacks.MONEY_MENU))
        rows.append(changes)
        others = []
        if skip_day:
            others.append(_button("skip", item_id, callbacks.SKIP, skip_day.toordinal()))
        if turn_anchor:
            others.append(_button("swap", item_id, callbacks.SWAP_TURN, turn_anchor.toordinal()))
        if others:
            rows.append(others)
    if undo:
        rows.append([_button("undo", item_id, callbacks.UNDO_DONE, undo)])
    elif undo_snooze is not None:
        rows.append([_button("undo", item_id, callbacks.UNDO_SNOOZE, undo_snooze)])
    return rows


def snooze_menu(
    item_id: uuid.UUID, offered: Sequence[str], revision: int, place: Sequence[str]
) -> layout.Keyboard:
    """`offered` are the choices `follow_up` gives now; `revision` is the snooze's, so that an old menu is refused."""
    row = [
        _button(name, item_id, callbacks.SNOOZE, code, revision)
        for choice, name, code in _SNOOZES
        if choice in offered
    ]
    row.append(_button("other_date", item_id, callbacks.ASK_SNOOZE_DATE, revision))
    return [row, [_back(texts.render("screen.back"), item_id, place)]]


def edit_menu(
    item_id: uuid.UUID,
    place: Sequence[str],
    *,
    urgent: bool,
    private: bool,
    moment: str | None,
    needs_home: bool | None,
) -> layout.Keyboard:
    """A switch carries the value it sets, so a double tap has one effect."""
    texts_row = [
        _named(_say("title"), item_id, callbacks.ASK_TITLE),
        _named(_say("note"), item_id, callbacks.ASK_NOTE),
        _named(texts.render("screen.category"), item_id, callbacks.PICK_MENU, CODES["category"], 1),
    ]
    links_row = [
        _named(texts.render("screen.project"), item_id, callbacks.PICK_MENU, CODES["project"], 1),
        _named(_say("people"), item_id, callbacks.PEOPLE_MENU),
        _named(_say("link"), item_id, callbacks.LINK_MENU, 1),
    ]
    switches = [
        _named(_say("urgent", value=_yes_no(urgent)), item_id, callbacks.SET_URGENT, int(not urgent)),
        _named(_say("private", value=_yes_no(private)), item_id, callbacks.SET_PRIVATE, int(not private)),
    ]
    # No moment means `free`.
    when = _say("moment", value=_say(f"moment_{moment or 'free'}"))
    rules = [
        _named(when, item_id, callbacks.MOMENT_MENU),
        _named(_say("trip", value=_say(_TRIPS[needs_home])), item_id, callbacks.TRIP_MENU),
    ]
    return [texts_row, links_row, switches, rules, [_back(texts.render("screen.back"), item_id, place)]]


def people_menu(item_id: uuid.UUID, names: Mapping[str, str], place: Sequence[str]) -> layout.Keyboard:
    """The role is picked first. `names` says what each role is called."""
    rows = [
        [_named(names[role], item_id, callbacks.PICK_MENU, CODES[f"person_{role}"], 1) for role in row]
        for row in _PEOPLE_ROWS
    ]
    return [*rows, [_back(texts.render("screen.back"), item_id, place)]]


def picker(
    item_id: uuid.UUID,
    field: str,
    entries: Sequence[Entry],
    held: Collection[uuid.UUID],
    moves: layout.Keyboard,
    place: Sequence[str],
    *,
    removable: bool,
) -> layout.Keyboard:
    """One page of what `field` can be, the ones the item has marked. A category or a project has its own «Quitar»;
    a marked person is removed by their button, unless not `removable`.
    """
    person = field.startswith("person_")
    rows = []
    for entry in entries:
        name, action = layout.short(entry.name), callbacks.SET_ENTRY
        if entry.id in held:
            if person and removable:
                name, action = _say("marked_remove", name=name), callbacks.REMOVE_ENTRY
            else:
                name = _say("marked", name=name)
        rows.append([_named(name, item_id, action, CODES[field], entry.id)])
    last = [_named(_say("new"), item_id, callbacks.ASK_NAME, CODES[field])]
    if held and not person:
        [current] = held
        last.insert(0, _named(_say("remove"), item_id, callbacks.REMOVE_ENTRY, CODES[field], current))
    return [*rows, *moves, last, [_back(texts.render("screen.back"), item_id, place)]]


def which_menu(item_id: uuid.UUID, field: str, people: Sequence[Entry], place: Sequence[str]) -> layout.Keyboard:
    """The people a typed name may mean."""
    rows = [
        [_named(layout.short(each.name), item_id, callbacks.SET_NAMED, CODES[field], each.id)] for each in people
    ]
    return [*rows, [_back(texts.render("screen.back"), item_id, place)]]


def date_menu(
    item_id: uuid.UUID, offered: Sequence[str], dated: Collection[str], place: Sequence[str]
) -> layout.Keyboard:
    """The roles of `offered`. One in `dated` opens its choices, an empty one asks at once."""
    row = [
        _named(_say(role), item_id, callbacks.DATE_ROLE if role in dated else callbacks.ASK_DATE, role)
        for role in offered
    ]
    return [row, [_back(texts.render("screen.back"), item_id, place)]]


def date_role_menu(item_id: uuid.UUID, role: str, place: Sequence[str], *, removable: bool) -> layout.Keyboard:
    row = [_named(_say("change"), item_id, callbacks.ASK_DATE, role)]
    if removable:
        row.append(_named(_say("remove"), item_id, callbacks.REMOVE_DATE, role))
    return [row, [_back(texts.render("screen.back"), item_id, place)]]


def remind_menu(item_id: uuid.UUID, place: Sequence[str]) -> layout.Keyboard:
    row = [
        _named(_say("pace"), item_id, callbacks.PACE_MENU),
        _named(_say("repeat"), item_id, callbacks.REPEAT_MENU),
        _named(_say("ignore"), item_id, callbacks.IGNORE_MENU),
    ]
    links_row = [
        _named(_say("turns"), item_id, callbacks.TURNS_MENU),
        _named(_say("wait"), item_id, callbacks.WAIT_MENU, 1),
    ]
    return [row, links_row, [_back(texts.render("screen.back"), item_id, place)]]


def pace_menu(item_id: uuid.UUID, choices: Sequence[tuple[str, str]], place: Sequence[str]) -> layout.Keyboard:
    """`choices` are the preset and what it is called."""
    buttons = [_named(words, item_id, callbacks.SET_PACE, preset) for preset, words in choices]
    normal = _named(_say("normal"), item_id, callbacks.SET_PACE, "")
    return [*_rows(buttons), [normal], [_back(texts.render("screen.back"), item_id, place)]]


def repeat_menu(item_id: uuid.UUID, place: Sequence[str]) -> layout.Keyboard:
    """What the repeat counts from is picked first."""
    sources = [
        _named(_say("from_date"), item_id, callbacks.REPEAT_FROM_MENU, "date"),
        _named(_say("from_done"), item_id, callbacks.REPEAT_FROM_MENU, "done"),
    ]
    none = _named(_say("no_repeat"), item_id, callbacks.SET_REPEAT, "", "")
    return [sources, [none], [_back(texts.render("screen.back"), item_id, place)]]


def repeat_from_menu(
    item_id: uuid.UUID, repeat_from: str, choices: Sequence[tuple[str, str]], place: Sequence[str]
) -> layout.Keyboard:
    buttons = [_named(words, item_id, callbacks.SET_REPEAT, preset, repeat_from) for preset, words in choices]
    return [*_rows(buttons), [_back(texts.render("screen.back"), item_id, place)]]


def ignore_menu(item_id: uuid.UUID, ways: Sequence[str], place: Sequence[str]) -> layout.Keyboard:
    row = [_named(_say(f"ignore_{way}"), item_id, callbacks.SET_IGNORE, way) for way in ways]
    return [row, [_back(texts.render("screen.back"), item_id, place)]]


def turns_menu(item_id: uuid.UUID, choices: Sequence[tuple[int, str]], place: Sequence[str]) -> layout.Keyboard:
    """`choices` are the days of a turn and what it is called."""
    buttons = [_named(words, item_id, callbacks.SET_TURN, days) for days, words in choices]
    none = _named(_say("no_turns"), item_id, callbacks.SET_TURN, "")
    return [*_rows(buttons), [none], [_back(texts.render("screen.back"), item_id, place)]]


def wait_menu(
    item_id: uuid.UUID,
    others: Sequence[tuple[uuid.UUID, str]],
    awaited: uuid.UUID | None,
    moves: layout.Keyboard,
    place: Sequence[str],
) -> layout.Keyboard:
    """One page of the items that can be waited for, as id and title."""
    rows = []
    for other_id, title in others:
        name = layout.short(title)
        if other_id == awaited:
            name = _say("marked", name=name)
        rows.append([_named(name, item_id, callbacks.SET_WAIT, other_id)])
    none = _named(_say("no_wait"), item_id, callbacks.SET_WAIT, "")
    return [*rows, *moves, [none], [_back(texts.render("screen.back"), item_id, place)]]


def link_menu(
    item_id: uuid.UUID,
    linked: Sequence[tuple[uuid.UUID, str]],
    others: Sequence[tuple[uuid.UUID, str]],
    moves: layout.Keyboard,
    place: Sequence[str],
) -> layout.Keyboard:
    """One page: the linked items, whose buttons unlink, then those that can be linked, as id and title."""
    rows = [
        [_named(_say("marked_remove", name=layout.short(title)), item_id, callbacks.UNLINK, other_id)]
        for other_id, title in linked
    ]
    rows += [[_named(layout.short(title), item_id, callbacks.LINK, other_id)] for other_id, title in others]
    return [*rows, *moves, [_back(texts.render("screen.back"), item_id, place)]]


def moment_menu(item_id: uuid.UUID, place: Sequence[str]) -> layout.Keyboard:
    buttons = [
        _named(_say(f"moment_{moment}"), item_id, callbacks.SET_MOMENT, moment) for moment in availability.MOMENTS
    ]
    return [buttons[:2], buttons[2:], [_back(texts.render("screen.back"), item_id, place)]]


def trip_menu(item_id: uuid.UUID, place: Sequence[str]) -> layout.Keyboard:
    row = [_named(_say(_TRIPS[value]), item_id, callbacks.SET_TRIP, int(value)) for value in (True, False)]
    return [row, [_back(texts.render("screen.back"), item_id, place)]]


def note_menu(item_id: uuid.UUID, place: Sequence[str]) -> layout.Keyboard:
    """Shown while the note is asked, if there is one to remove."""
    remove = _named(_say("remove"), item_id, callbacks.REMOVE_NOTE)
    return [[remove], [_back(texts.render("screen.back"), item_id, place)]]


def keep_or_drop(
    item_id: uuid.UUID, revision: int, day: int, place: Sequence[str]
) -> layout.Keyboard:
    """The question of an item snoozed many times, with the undo of the last one. `day` is the occurrence's ordinal,
    or 0: a new date asked from here is refused once the item moved on.
    """
    question = [
        _button("keep", item_id, callbacks.KEEP, revision),
        _button("other_date", item_id, callbacks.ASK_NEW_DATE, revision, day),
        _button("drop", item_id, callbacks.DROP),
    ]
    undo = _button("undo", item_id, callbacks.UNDO_SNOOZE, revision)
    return [question, [undo], [_back(texts.render("screen.back"), item_id, place)]]


def money_question(item_id: uuid.UUID, offered: layout.Keyboard, place: Sequence[str]) -> layout.Keyboard:
    """The choices of a reminder's question about money left, as choices of the view; «No cerrar» draws it again."""
    row = []
    for button in (button for offered_row in offered for button in offered_row):
        code, parts = callbacks.unpack(button["callback_data"])
        if code != callbacks.KEEP_OPEN:
            data = callbacks.pack(callbacks.VIEW_ACT, item_id, code, *parts[1:])
            row.append({"text": button["text"], "callback_data": data})
    return [[*row, _back(layout.say("not_close"), item_id, place)]]


def _rows(buttons: Sequence[layout.Button]) -> layout.Keyboard:
    return [list(buttons[start : start + _CHOICES_PER_ROW]) for start in range(0, len(buttons), _CHOICES_PER_ROW)]


def _say(name: str, /, **values: object) -> str:
    return texts.render(f"edit.{name}", **values)


def _yes_no(value: bool) -> str:
    return texts.render("screen.yes" if value else "screen.no")


def _back(text: str, item_id: uuid.UUID, place: Sequence[str]) -> layout.Button:
    """The button that draws the view again."""
    return {"text": text, "callback_data": callbacks.pack(callbacks.VIEW, item_id, *place)}


def _button(name: str, item_id: uuid.UUID, action: str, *values: uuid.UUID | int | str) -> layout.Button:
    return _named(layout.say(name), item_id, action, *values)


def _named(text: str, item_id: uuid.UUID, action: str, *values: uuid.UUID | int | str) -> layout.Button:
    return {"text": text, "callback_data": callbacks.pack(callbacks.VIEW_ACT, item_id, action, *values)}
