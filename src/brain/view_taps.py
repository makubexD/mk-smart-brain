"""What a tap on an item's view does. It calls an operation of its module and holds no rule of its own.

A view button names the item, an action and up to two values; an action that a reminder has too is named by its code.
"""

import tomllib
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path

import psycopg

from brain import (
    availability,
    calendar_store,
    callbacks,
    follow_up,
    item_taps,
    items,
    layout,
    ledger,
    lists,
    occurrences,
    pacing,
    prompts,
    replies,
    screen_text,
    screens,
    settings,
    states,
    view_edit_text,
    view_money,
    views,
)  # fmt: skip
from brain.db.session import as_user
from brain.errors import HeldOpen, NotFound
from brain.outgoing import Call, Outgoing, say

# The choices of «Avisos», read on each use.
PRESETS = Path(__file__).parent / "data" / "presets.toml"
_UNITS = {"h": "hour", "d": "day", "w": "week", "m": "month", "y": "year"}
_SWITCH = {"0": False, "1": True}.__getitem__
_MOMENT = {moment: moment for moment in availability.MOMENTS}.__getitem__
_FIELD = view_edit_text.FIELDS.__getitem__
_ROLE = {role: role for role in occurrences.ROLES}.__getitem__
_SOURCE = {source: source for source in follow_up.REPEAT_FROM}.__getitem__
# Empty when the repeat ends.
_SOURCE_OR_NONE = {source: source for source in (*follow_up.REPEAT_FROM, "")}.__getitem__
_IGNORE = {way: way for way in follow_up.ON_IGNORE}.__getitem__


def _id_or_none(text: str) -> uuid.UUID | None:
    return callbacks.to_id(text) if text else None


def _page(text: str) -> int:
    number = callbacks.to_int(text)
    if not number:
        raise ValueError("pages count from 1")
    return number


# What each value of an action is read with.
_VALUES: dict[str, tuple[Callable[[str], object], ...]] = {
    callbacks.DONE: (callbacks.to_int,),
    callbacks.DONE_PAID: (callbacks.to_int, callbacks.to_int),
    callbacks.DONE_FORGIVEN: (callbacks.to_int, callbacks.to_int),
    callbacks.UNDO_DONE: (callbacks.to_id,),
    callbacks.DROP: (),
    callbacks.DROP_KEEPING_BALANCE: (),
    callbacks.DROP_FORGIVING: (callbacks.to_int,),
    callbacks.UNDO_DROP: (),
    callbacks.SNOOZE_MENU: (),
    callbacks.EDIT_MENU: (),
    callbacks.ASK_TITLE: (),
    callbacks.ASK_NOTE: (),
    callbacks.REMOVE_NOTE: (),
    callbacks.SET_URGENT: (_SWITCH,),
    callbacks.SET_PRIVATE: (_SWITCH,),
    callbacks.MOMENT_MENU: (),
    callbacks.SET_MOMENT: (_MOMENT,),
    callbacks.TRIP_MENU: (),
    callbacks.SET_TRIP: (_SWITCH,),
    callbacks.PEOPLE_MENU: (),
    callbacks.PICK_MENU: (_FIELD, _page),
    callbacks.SET_ENTRY: (_FIELD, callbacks.to_id),
    callbacks.SET_NAMED: (_FIELD, callbacks.to_id),
    callbacks.REMOVE_ENTRY: (_FIELD, callbacks.to_id),
    callbacks.ASK_NAME: (_FIELD,),
    callbacks.DATE_MENU: (),
    callbacks.DATE_ROLE: (_ROLE,),
    callbacks.ASK_DATE: (_ROLE,),
    callbacks.REMOVE_DATE: (_ROLE,),
    callbacks.REMIND_MENU: (),
    callbacks.PACE_MENU: (),
    callbacks.SET_PACE: (str,),
    callbacks.REPEAT_MENU: (),
    callbacks.REPEAT_FROM_MENU: (_SOURCE,),
    callbacks.SET_REPEAT: (str, _SOURCE_OR_NONE),
    callbacks.IGNORE_MENU: (),
    callbacks.SET_IGNORE: (_IGNORE,),
    callbacks.TURNS_MENU: (),
    callbacks.SET_TURN: (str,),
    callbacks.WAIT_MENU: (_page,),
    callbacks.SET_WAIT: (_id_or_none,),
    callbacks.LINK_MENU: (_page,),
    callbacks.LINK: (callbacks.to_id,),
    callbacks.UNLINK: (callbacks.to_id,),
    callbacks.SNOOZE: (item_taps._CHOICES.__getitem__, callbacks.to_int),
    callbacks.UNDO_SNOOZE: (callbacks.to_int,),
    callbacks.ASK_SNOOZE_DATE: (callbacks.to_int,),
    callbacks.KEEP: (callbacks.to_int,),
    callbacks.ASK_NEW_DATE: (callbacks.to_int, callbacks.to_int),
    callbacks.SKIP: (item_taps._to_day,),
    callbacks.SWAP_TURN: (item_taps._to_day,),
    **view_money.VALUES,
}
# The actions that only change the buttons under the view.
_MENUS = frozenset(
    {
        callbacks.SNOOZE_MENU,
        callbacks.EDIT_MENU,
        callbacks.MOMENT_MENU,
        callbacks.TRIP_MENU,
        callbacks.PEOPLE_MENU,
        callbacks.PICK_MENU,
        callbacks.DATE_MENU,
        callbacks.DATE_ROLE,
        callbacks.REMIND_MENU,
        callbacks.PACE_MENU,
        callbacks.REPEAT_MENU,
        callbacks.REPEAT_FROM_MENU,
        callbacks.IGNORE_MENU,
        callbacks.TURNS_MENU,
        callbacks.WAIT_MENU,
        callbacks.LINK_MENU,
        *view_money.MENUS,
    }
)
# The actions whose value is a second item they change or wait for.
_ON_OTHER = frozenset({callbacks.SET_WAIT, callbacks.LINK, callbacks.UNLINK})
# The actions of a closed item; every other one needs it open.
_UNDOS = frozenset({callbacks.UNDO_DONE, callbacks.UNDO_DROP})
_DONES = {callbacks.DONE: None, callbacks.DONE_PAID: "paid", callbacks.DONE_FORGIVEN: "forgive"}
_DROPS = {callbacks.DROP: None, callbacks.DROP_KEEPING_BALANCE: "keep", callbacks.DROP_FORGIVING: "forgive"}


@dataclass(frozen=True)
class _Tap:
    conn: psycopg.Connection
    user_id: uuid.UUID
    at: datetime
    item_id: uuid.UUID
    action: str
    values: list


def tap(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, parts: list[str], message: dict) -> Outgoing:
    """A tap that is stale or refused writes nothing and only says so."""
    gone = Outgoing(toast=layout.say("gone"))
    try:
        packed, action, *texts = parts
        item_id = callbacks.to_id(packed)
        values = [read(text) for read, text in zip(_VALUES[action], texts, strict=True)]
    except KeyError, ValueError, OverflowError:
        return gone
    if action in _MENUS:
        return _menu(conn, user_id, at, item_id, action, values, message)
    if action == callbacks.HISTORY:
        return _history(conn, user_id, at, item_id, values[0], message)
    tapped = _Tap(conn, user_id, at, item_id, action, values)
    undo, title = None, None

    def act() -> item_taps.Result:
        nonlocal undo, title
        if action not in _UNDOS | view_money.ON_CLOSED and item_taps._state(conn, user_id, item_id) != "open":
            return item_taps.Result(layout.say("gone"))
        before = _completions(tapped)
        try:
            result = _apply(tapped, _place(message))
        except HeldOpen as held:
            # Caught here and not by `on_item`, so that its «Volver» goes where the view's does.
            said = item_taps.held_open_in(conn, user_id, held.item_id, _place(message))
            return item_taps.Result(notices=(said,), refused=True)
        # A done that leaves the item open, a repeating one, offers its undo on the view.
        if action in _DONES and item_taps._state(conn, user_id, item_id) == "open":
            undo = next(iter(_completions(tapped) - before), None)
        if _question_of(result):
            title = item_taps.item_title(conn, user_id, item_id)
        return result

    # Who waits for whom is locked before the item, as a drop takes the two.
    waits = action in _DROPS or action == callbacks.SET_WAIT
    other_id = values[0] if action in _ON_OTHER else None
    result = item_taps.on_item(conn, user_id, item_id, at, act, waits=waits, other_id=other_id)
    # A second tap says so and leaves the view, with its «Deshacer», as the first one drew it.
    # shortcut: if Telegram refused the first tap's edit, its redelivery says so and leaves the old menu, though
    # the change was saved. «Volver» draws the view again.
    if result.toast in (layout.say("gone"), layout.say("already")):
        return Outgoing(toast=result.toast, redraw=result.redraw is not None)
    out = Outgoing(toast=result.toast, redraw=result.redraw is not None, asks=result.asks)
    if result.screen:
        return replace(out, calls=(_edit(message, *result.screen),))
    # A question is answered in words: the view stays, with the buttons its question brings.
    if result.asks:
        if result.keyboard is None:
            return out
        params = {"chat_id": message["chat"]["id"], "message_id": message["message_id"]}
        markup = {"reply_markup": {"inline_keyboard": result.keyboard}}
        return replace(out, calls=(Call("editMessageReplyMarkup", params | markup),))
    return replace(out, calls=_calls(tapped, result, undo, title, message))


def _menu(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    action: str,
    values: list,
    message: dict,
) -> Outgoing:
    """It changes nothing: only the buttons under the view."""
    gone = Outgoing(toast=layout.say("gone"))
    place = _place(message)
    try:
        with as_user(conn, user_id):
            # Another user's item is not found.
            states.lock_item(conn, user_id, item_id)
            if item_taps._state(conn, user_id, item_id) != "open":
                return gone
            text, _ = screens.item_view_in(conn, user_id, at, item_id, place)
            keyboard = _menu_keyboard(conn, user_id, at, item_id, action, values, place)
    except NotFound:
        return gone
    return Outgoing(calls=(_edit(message, text, keyboard),))


def _history(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, item_id: uuid.UUID, page: int, message: dict
) -> Outgoing:
    """It changes nothing and is of a closed item too: the message becomes the history."""
    try:
        with as_user(conn, user_id):
            # Another user's item is not found.
            states.lock_item(conn, user_id, item_id)
            screen = view_money.history_in(conn, user_id, at, item_id, page, _place(message))
    except NotFound:
        return Outgoing(toast=layout.say("gone"))
    return Outgoing(calls=(_edit(message, *screen),))


def _menu_keyboard(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    action: str,
    values: list,
    place: list[str],
) -> layout.Keyboard:
    match action:
        case callbacks.EDIT_MENU:
            query = "SELECT urgent, is_private FROM item WHERE user_id = %s AND id = %s"
            urgent, private = conn.execute(query, [user_id, item_id]).fetchone()
            rules = calendar_store.item_rules_in(conn, user_id, item_id)
            return view_edit_text.edit_menu(
                item_id, place, urgent=urgent, private=private, moment=rules.moment, needs_home=rules.needs_home
            )
        case callbacks.MOMENT_MENU:
            return view_edit_text.moment_menu(item_id, place)
        case action if action in view_money.MENUS:
            return view_money.menu_in(conn, user_id, item_id, action, values, place)
        case callbacks.TRIP_MENU:
            return view_edit_text.trip_menu(item_id, place)
        case callbacks.PEOPLE_MENU:
            direction = _direction(conn, user_id, item_id)
            names = {role: screen_text.role_name(role, direction) for role in items.PERSON_ROLES}
            return view_edit_text.people_menu(item_id, names, place)
        case callbacks.PICK_MENU:
            return _picker(conn, user_id, item_id, *values, place)
        case callbacks.REMIND_MENU:
            return view_edit_text.remind_menu(item_id, place)
        case callbacks.PACE_MENU:
            return view_edit_text.pace_menu(item_id, _choices("pace"), place)
        case callbacks.REPEAT_MENU:
            return view_edit_text.repeat_menu(item_id, place)
        case callbacks.REPEAT_FROM_MENU:
            return view_edit_text.repeat_from_menu(item_id, values[0], _choices("repeat"), place)
        case callbacks.IGNORE_MENU:
            return view_edit_text.ignore_menu(item_id, follow_up.ON_IGNORE, place)
        case callbacks.TURNS_MENU:
            # Turns are taken with the `with` person: with nobody there, one is picked first.
            if not _held(conn, user_id, item_id, "person_with"):
                return _picker(conn, user_id, item_id, "person_with", 1, place)
            return view_edit_text.turns_menu(item_id, _turn_choices(), place)
        case callbacks.WAIT_MENU:
            return _wait_menu(conn, user_id, at, item_id, values[0], place)
        case callbacks.LINK_MENU:
            return _link_menu(conn, user_id, at, item_id, values[0], place)
        case callbacks.DATE_MENU:
            dates = occurrences.dates_of(conn, user_id, item_id)
            offered = offered_roles(conn, user_id, item_id)
            return view_edit_text.date_menu(item_id, offered, dates, place)
        case callbacks.DATE_ROLE:
            [role] = values
            if role not in occurrences.dates_of(conn, user_id, item_id):
                raise NotFound
            removable = role != _repeating_role(conn, user_id, item_id)
            return view_edit_text.date_role_menu(item_id, role, place, removable=removable)
        case _:
            offered = follow_up.snooze_choices_in(conn, user_id, at)
            revision = item_taps._revision(conn, user_id, item_id)
            return view_edit_text.snooze_menu(item_id, offered, revision, place)


def _listed_presets(name: str) -> list:
    return tomllib.loads(PRESETS.read_text(encoding="utf-8"))[name]


def _presets(name: str) -> dict[str, tuple[int, str]]:
    """Each preset of `name` as the file writes it, with its number and unit."""
    return {preset: (int(preset[:-1]), _UNITS[preset[-1]]) for preset in _listed_presets(name)}


def _choices(name: str) -> list[tuple[str, str]]:
    return [
        (preset, replies.every_words({"every": every, "unit": unit, "up_to": None}))
        for preset, (every, unit) in _presets(name).items()
    ]


def _turn_choices() -> list[tuple[int, str]]:
    return [
        (days, replies.every_words({"every": days, "unit": "day", "up_to": None})) for days in _listed_presets("turns")
    ]


def _set_turn(tapped: _Tap, preset: str) -> item_taps.Result:
    conn, user_id, item_id = tapped.conn, tapped.user_id, tapped.item_id
    offered = {str(days): days for days in _listed_presets("turns")} | {"": None}
    if preset not in offered:
        return item_taps.Result(layout.say("gone"))
    turns = follow_up.rhythm_in(conn, user_id, item_id).turns
    # The same length again would start the turns over, and lose whose turn it is.
    if offered[preset] != (turns[0] if turns else None):
        follow_up.set_turn_in(conn, user_id, item_id, tapped.at, offered[preset])
    return item_taps.Result()


def _wait_menu(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    requested: int,
    place: list[str],
) -> layout.Keyboard:
    size = settings.registry.value(conn, user_id, screens.PAGE_SIZE_KEY)
    filters = {"without_held": True, "exclude": {item_id}}
    page = screen_text.page_of(requested, views.count_in(conn, user_id, **filters), size)
    moves = screen_text.moves(page, callbacks.VIEW_ACT, item_id, callbacks.WAIT_MENU)
    shown = views.listing_in(conn, user_id, at, **filters, limit=size, offset=page.offset)
    # An ended wait is not marked: it can be set again.
    awaited_id = follow_up.rhythm_in(conn, user_id, item_id).awaited_id
    others = [(other.id, other.title) for other in shown]
    return view_edit_text.wait_menu(item_id, others, awaited_id, moves, place)


def _link_menu(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    requested: int,
    place: list[str],
) -> layout.Keyboard:
    """The pages run over the linked items, whatever their state, and then the open ones."""
    linked = views.linked_in(conn, user_id, item_id)
    size = settings.registry.value(conn, user_id, screens.PAGE_SIZE_KEY)
    filters = {"without_held": True, "exclude": {item_id, *(other.id for other in linked)}}
    page = screen_text.page_of(requested, len(linked) + views.count_in(conn, user_id, **filters), size)
    moves = screen_text.moves(page, callbacks.VIEW_ACT, item_id, callbacks.LINK_MENU)
    shown = linked[page.offset : page.offset + size]
    offset = max(0, page.offset - len(linked))
    others = views.listing_in(conn, user_id, at, **filters, limit=size - len(shown), offset=offset)
    return view_edit_text.link_menu(
        item_id,
        [(other.id, other.title) for other in shown],
        [(other.id, other.title) for other in others],
        moves,
        place,
    )


def _link(tapped: _Tap, other_id: uuid.UUID) -> item_taps.Result:
    """A link already made or already removed writes nothing."""
    conn, user_id, item_id, at = tapped.conn, tapped.user_id, tapped.item_id, tapped.at
    linked = other_id in {other.id for other in views.linked_in(conn, user_id, item_id)}
    if tapped.action == callbacks.UNLINK:
        if not linked:
            return item_taps.Result(layout.say("gone"))
        items.unlink_in(conn, user_id, item_id, at, other_id)
    elif not linked:
        items.link_in(conn, user_id, item_id, at, other_id)
    return item_taps.Result()


def _set_pace(tapped: _Tap, preset: str) -> item_taps.Result:
    offered = _presets("pace") | {"": (None, None)}
    if preset not in offered:
        return item_taps.Result(layout.say("gone"))
    follow_up.set_pace_in(tapped.conn, tapped.user_id, tapped.item_id, tapped.at, *offered[preset])
    return item_taps.Result()


def _set_repeat(tapped: _Tap, preset: str, source: str) -> item_taps.Result:
    conn, user_id, item_id, at = tapped.conn, tapped.user_id, tapped.item_id, tapped.at
    if not preset and not source:
        follow_up.set_repeat_in(conn, user_id, item_id, at, None, None)
        return item_taps.Result()
    offered = _presets("repeat")
    if preset not in offered or not source:
        return item_taps.Result(layout.say("gone"))
    follow_up.set_repeat_in(conn, user_id, item_id, at, *offered[preset], source)
    return item_taps.Result()


def _picker(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, field: str, requested: int, place: list[str]
) -> layout.Keyboard:
    kind = _kind(field)
    held = _held(conn, user_id, item_id, field)
    # Archived ones are left out, except those the item has and can only lose here.
    entries = [
        entry
        for entry in lists.entries_in(conn, user_id, kind, archived=True)
        if entry.archived_at is None or (kind == "person" and entry.id in held)
    ]
    size = settings.registry.value(conn, user_id, screens.PAGE_SIZE_KEY)
    page = screen_text.page_of(requested, len(entries), size)
    moves = screen_text.moves(page, callbacks.VIEW_ACT, item_id, callbacks.PICK_MENU, view_edit_text.CODES[field])
    shown = entries[page.offset : page.offset + size]
    removable = not _is_fixed(conn, user_id, item_id, field)
    return view_edit_text.picker(item_id, field, shown, held, moves, place, removable=removable)


def _repeating_role(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> str | None:
    occurrence = occurrences.occurrence_of(conn, user_id, item_id)
    return occurrence.role if occurrence else None


def offered_roles(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> tuple[str, ...]:
    """The roles a date can be given in: no other date ranks above the one that repeats."""
    repeating = _repeating_role(conn, user_id, item_id)
    if repeating is None:
        return occurrences.ROLES
    return occurrences.ROLES[occurrences.ROLES.index(repeating) :]


def set_day_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, role: str, day: date
) -> None:
    """Put the date of `role` on `day`: a clock time keeps its hour and a range its length. ValueError for a day the
    repeat does not take.
    """
    dates = occurrences.dates_of(conn, user_id, item_id)
    # The date that drives the item is moved as «Otra fecha» moves it.
    if role == next((each for each in occurrences.ROLES if each in dates), None):
        follow_up.reschedule_in(conn, user_id, item_id, at, day)
        return
    if role not in dates:
        items.set_date_in(conn, user_id, item_id, at, role, items.Day(day, day))
        return
    zone = calendar_store.zone_of(conn, user_id)
    moved = occurrences.shifted(dates[role], day - pacing.day_of(dates[role], zone), zone)
    value = items.At(moved.at) if moved.at else items.Day(moved.first_day, moved.last_day)
    items.set_date_in(conn, user_id, item_id, at, role, value)


def give_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, field: str, entry_id: uuid.UUID
) -> None:
    """The item takes the entry: its category, its project, or a person in a role. NotFound if the entry is gone or
    archived.
    """
    kind = _kind(field)
    if entry_id not in {entry.id for entry in lists.entries_in(conn, user_id, kind)}:
        raise NotFound
    held = _held(conn, user_id, item_id, field)
    if entry_id in held:
        return
    if kind != "person":
        items.edit_in(conn, user_id, item_id, at, **{f"{kind}_id": entry_id})
        return
    role = field.removeprefix("person_")
    # A money item has one counterparty: the one before leaves only if the new one is taken.
    with conn.transaction():
        if _is_fixed(conn, user_id, item_id, field):
            for other in held:
                items.remove_person_in(conn, user_id, item_id, at, other, role)
        items.add_person_in(conn, user_id, item_id, at, entry_id, role)


def _take_away(tapped: _Tap, field: str, entry_id: uuid.UUID) -> item_taps.Result:
    """The item loses the entry it has. A button for one it no longer has is stale."""
    conn, user_id, item_id, at = tapped.conn, tapped.user_id, tapped.item_id, tapped.at
    if entry_id not in _held(conn, user_id, item_id, field) or _is_fixed(conn, user_id, item_id, field):
        return item_taps.Result(layout.say("gone"))
    if _kind(field) != "person":
        items.edit_in(conn, user_id, item_id, at, **{f"{field}_id": None})
        return item_taps.Result()
    role = field.removeprefix("person_")
    items.remove_person_in(conn, user_id, item_id, at, entry_id, role)
    # Turns are taken with the `with` person: with nobody left they end.
    turns = follow_up.rhythm_in(conn, user_id, item_id).turns
    if role == "with" and turns and not _held(conn, user_id, item_id, field):
        follow_up.set_turn_in(conn, user_id, item_id, at, None)
    return item_taps.Result()


def _kind(field: str) -> str:
    return "person" if field.startswith("person_") else field


def _held(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, field: str) -> set[uuid.UUID]:
    """What the item has in `field` now."""
    item = views.item_in(conn, user_id, item_id)
    if _kind(field) == "person":
        return {person_id for person_id, role in item.people if f"person_{role}" == field}
    entry_id = item.category_id if field == "category" else item.project_id
    return {entry_id} if entry_id else set()


def _direction(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> str | None:
    """That of the item's money, if it has any."""
    if not ledger.has_money_in(conn, user_id, item_id):
        return None
    return ledger.balance_in(conn, user_id, item_id).direction


def _is_fixed(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, field: str) -> bool:
    """Whether what `field` holds is only replaced, never removed."""
    return field == "person_counterparty" and ledger.has_money_in(conn, user_id, item_id)


def _ask_text(tapped: _Tap, place: list[str]) -> item_taps.Result:
    """The title or the note, asked in words; the answer shows the view."""
    conn, user_id, item_id = tapped.conn, tapped.user_id, tapped.item_id
    kind = "title" if tapped.action == callbacks.ASK_TITLE else "note"
    asked = prompts.say(f"ask.{kind}", title=item_taps.item_title(conn, user_id, item_id))
    question = prompts.Question(kind, asked, item_id=item_id, subject=prompts.VIEW_SUBJECT)
    keyboard = None
    if kind == "note" and _note(tapped):
        keyboard = view_edit_text.note_menu(item_id, place)
    return item_taps.Result(asks=(question,), keyboard=keyboard)


def _note(tapped: _Tap) -> str | None:
    query = "SELECT note FROM item WHERE user_id = %s AND id = %s"
    return tapped.conn.execute(query, [tapped.user_id, tapped.item_id]).fetchone()[0]


def _ask(tapped: _Tap) -> item_taps.Result:
    """The day of a snooze or of the date itself, asked in words; the answer shows the view."""
    conn, user_id, item_id = tapped.conn, tapped.user_id, tapped.item_id
    revision, *day = tapped.values
    gone = item_taps.Result(layout.say("gone"))
    if item_taps._revision(conn, user_id, item_id) != revision:
        return gone
    kind, key = "snooze", "ask.snooze_date"
    if tapped.action == callbacks.ASK_NEW_DATE:
        # A done or a skip leaves the revision, and the question would move the next occurrence.
        occurrence = occurrences.occurrence_of(conn, user_id, item_id)
        if day != [occurrence.day.toordinal() if occurrence else 0]:
            return gone
        kind, key = "reschedule", "ask.new_date"
    asked = prompts.say(key, title=item_taps.item_title(conn, user_id, item_id))
    question = prompts.Question(kind, asked, item_id=item_id, seen=revision, subject=prompts.VIEW_SUBJECT)
    return item_taps.Result(asks=(question,))


def _ask_date(tapped: _Tap, role: str) -> item_taps.Result:
    """The day of a role, asked in words; the answer is refused once the item moved on."""
    conn, user_id, item_id = tapped.conn, tapped.user_id, tapped.item_id
    if role not in offered_roles(conn, user_id, item_id):
        return item_taps.Result(layout.say("gone"))
    asked = prompts.say("ask.date", title=item_taps.item_title(conn, user_id, item_id))
    revision = item_taps._revision(conn, user_id, item_id)
    question = prompts.Question("date", asked, item_id=item_id, seen=revision, subject=role)
    return item_taps.Result(asks=(question,))


def _apply(tapped: _Tap, place: list[str]) -> item_taps.Result:
    conn, user_id, item_id, at = tapped.conn, tapped.user_id, tapped.item_id, tapped.at
    match tapped.action:
        case callbacks.UNDO_DONE:
            ledger.undo_done_in(conn, user_id, item_id, tapped.values[0], at)
            return item_taps.Result()
        case callbacks.UNDO_DROP:
            undone = ledger.undo_drop_in(conn, user_id, item_id, at)
            return item_taps.Result() if undone else item_taps.Result(layout.say("gone"))
        case callbacks.SNOOZE:
            choice, revision = tapped.values
            # The reminder's snooze takes a stale button for a repeat; a view refuses it.
            if item_taps._revision(conn, user_id, item_id) != revision:
                return item_taps.Result(layout.say("gone"))
            return item_taps._snooze(conn, user_id, item_id, at, choice, revision)
        case callbacks.UNDO_SNOOZE:
            return item_taps._undo_snooze(conn, user_id, item_id, at, tapped.values[0])
        case callbacks.KEEP:
            return item_taps._keep(conn, user_id, item_id, at, tapped.values[0])
        case callbacks.ASK_TITLE | callbacks.ASK_NOTE:
            return _ask_text(tapped, place)
        case callbacks.REMOVE_NOTE:
            if not _note(tapped):
                return item_taps.Result(layout.say("gone"))
            items.edit_in(conn, user_id, item_id, at, note=None)
            return item_taps.Result()
        case callbacks.SET_URGENT:
            items.edit_in(conn, user_id, item_id, at, urgent=tapped.values[0])
            return item_taps.Result()
        case callbacks.SET_PRIVATE:
            items.edit_in(conn, user_id, item_id, at, is_private=tapped.values[0])
            return item_taps.Result()
        case callbacks.SET_MOMENT:
            availability.set_moment_in(conn, user_id, at, item_id, tapped.values[0])
            return item_taps.Result()
        case callbacks.SET_TRIP:
            # A write with no trip would clear a confirmed pause.
            if calendar_store.item_rules_in(conn, user_id, item_id).needs_home is not tapped.values[0]:
                availability.set_needs_home_in(conn, user_id, at, item_id, tapped.values[0])
            return item_taps.Result()
        case callbacks.SET_ENTRY:
            give_in(conn, user_id, item_id, at, *tapped.values)
            return item_taps.Result()
        case callbacks.SET_NAMED:
            field, entry_id = tapped.values
            # A refused one stays archived.
            with conn.transaction():
                if _kind(field) != "category":
                    lists.restore_in(conn, user_id, _kind(field), entry_id)
                give_in(conn, user_id, item_id, at, field, entry_id)
            return item_taps.Result()
        case callbacks.REMOVE_ENTRY:
            return _take_away(tapped, *tapped.values)
        case callbacks.ASK_NAME:
            asked = prompts.say("ask.new_name")
            question = prompts.Question("new_name", asked, item_id=item_id, subject=tapped.values[0])
            return item_taps.Result(asks=(question,))
        case callbacks.SET_PACE:
            return _set_pace(tapped, *tapped.values)
        case callbacks.SET_REPEAT:
            return _set_repeat(tapped, *tapped.values)
        case callbacks.SET_IGNORE:
            follow_up.set_on_ignore_in(conn, user_id, item_id, at, tapped.values[0])
            return item_taps.Result()
        case callbacks.SET_TURN:
            return _set_turn(tapped, *tapped.values)
        case callbacks.SET_WAIT:
            follow_up.set_wait_in(conn, user_id, item_id, at, tapped.values[0])
            return item_taps.Result()
        case callbacks.LINK | callbacks.UNLINK:
            return _link(tapped, *tapped.values)
        case callbacks.ASK_DATE:
            return _ask_date(tapped, *tapped.values)
        case callbacks.REMOVE_DATE:
            [role] = tapped.values
            if role not in occurrences.dates_of(conn, user_id, item_id):
                return item_taps.Result(layout.say("gone"))
            items.set_date_in(conn, user_id, item_id, at, role, None)
            return item_taps.Result()
        case callbacks.ASK_SNOOZE_DATE | callbacks.ASK_NEW_DATE:
            return _ask(tapped)
        case callbacks.SKIP:
            skipped = follow_up.skip_once_in(conn, user_id, item_id, at, tapped.values[0])
            return item_taps.Result() if skipped else item_taps.Result(layout.say("gone"))
        case callbacks.SWAP_TURN:
            if not follow_up.swap_turn_in(conn, user_id, item_id, at, tapped.values[0]):
                return item_taps.Result(layout.say("gone"))
            return item_taps.Result(layout.say("swapped"))
        case action if action in view_money.VALUES:
            return view_money.apply_in(conn, user_id, item_id, at, action, tapped.values, place)
        case action if action in _DROPS:
            return item_taps._drop(conn, user_id, item_id, at, _DROPS[action], *tapped.values)
        case action:
            count, *seen = tapped.values
            return item_taps._done(conn, user_id, item_id, count, at, _DONES[action], *seen)


def _completions(tapped: _Tap) -> set[uuid.UUID]:
    """The standing completions of the item, not those of another user's."""
    query = "SELECT id FROM completion WHERE user_id = %s AND item_id = %s AND undone_at IS NULL"
    return {row[0] for row in tapped.conn.execute(query, [tapped.user_id, tapped.item_id])}


def _question_of(result: item_taps.Result) -> tuple[str, layout.Keyboard] | None:
    """The question about money left; any other message of a result has no buttons."""
    return next(((text, keyboard) for text, keyboard in result.follow_ups if keyboard), None)


def _calls(
    tapped: _Tap, result: item_taps.Result, undo: uuid.UUID | None, title: str | None, message: dict
) -> tuple[Call, ...]:
    """The view as it reads now, or the question in its place, then what else is said."""
    chat_id = message["chat"]["id"]
    place = _place(message)
    if tapped.action == callbacks.SNOOZE:
        revision = tapped.values[1] + 1
        text, keyboard = screens.snoozed_view(tapped.conn, tapped.user_id, tapped.at, tapped.item_id, place, revision)
    elif question := _question_of(result):
        asked, offered = question
        text, keyboard = f"{title}\n{asked}", view_edit_text.money_question(tapped.item_id, offered, place)
    else:
        text, keyboard = screens.item_view(tapped.conn, tapped.user_id, tapped.at, tapped.item_id, place, undo)
    said = (say(chat_id, words) for words, buttons in result.follow_ups if not buttons)
    noticed = (say(chat_id, *each) for each in result.notices)
    return _edit(message, text, keyboard), *said, *noticed


def _place(message: dict) -> list[str]:
    # Telegram leaves the buttons out of a message it no longer gives.
    return screens.place_in(message.get("reply_markup", {}).get("inline_keyboard", []))


def _edit(message: dict, text: str, keyboard: layout.Keyboard) -> Call:
    params = {"chat_id": message["chat"]["id"], "message_id": message["message_id"], "text": text}
    return Call("editMessageText", params | {"reply_markup": {"inline_keyboard": keyboard}})
