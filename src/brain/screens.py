"""What each command and screen button shows (spec-telegram.md section 5)."""

import uuid
from collections.abc import Mapping
from datetime import date, datetime

import psycopg

from brain import (
    availability, calendar_store, callbacks, follow_up, item_taps, layout, ledger, line_facts, lists, occurrences,
    screen_text, settings, view_edit_text, view_money, views,
)  # fmt: skip
from brain.db.session import as_user
from brain.errors import NotFound
from brain.outgoing import Call, Outgoing, say

PAGE_SIZE_KEY = screen_text.PAGE_SIZE_KEY
_DEFAULT_PAGE_SIZE = 8
# More rows than this leave too little of each title in one message.
_MAX_PAGE_SIZE = 20

settings.registry.declare(
    settings.Setting(
        PAGE_SIZE_KEY, "int", _DEFAULT_PAGE_SIZE, "telegram", lambda size: 1 <= size <= _MAX_PAGE_SIZE
    )
)

# The codes of the screens' buttons.
CODES = (callbacks.LIST, callbacks.VIEW, callbacks.FILTERS)
# Where «Volver» of a view goes when the tapped message does not say.
_FIRST_PLACE = (callbacks.PENDING_LIST, "", "", "1")
_COMMANDS = {
    "hoy": callbacks.TODAY_LIST,
    "pendientes": callbacks.PENDING_LIST,
    "hechos": callbacks.DONE_LIST,
    "guardado": callbacks.HELD_LIST,
}


def command(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    name: str,
    chat_id: int,
    holidays: Mapping[date, str],
) -> Outgoing:
    """What `/name` shows; a name that is no command shows the help."""
    keyboard = []
    if kind := _COMMANDS.get(name):
        text, keyboard = _list(conn, user_id, at, kind, None, 1)
    elif money_screen := _MONEY_SCREENS.get(name):
        text = money_screen(conn, user_id)
    elif name == "horario":
        text = _week(conn, user_id, at, holidays)
    elif name == "ajustes":
        text = _settings(conn, user_id)
    else:
        text = screen_text.help_screen()
    return Outgoing((say(chat_id, text, keyboard, reply_keyboard=screen_text.bottom_keyboard()),))


def tap(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    code: str,
    parts: list[str],
    message: dict,
) -> Outgoing:
    """What the tapped message turns into."""
    gone = Outgoing(toast=layout.say("gone"))
    try:
        if code == callbacks.VIEW:
            text, keyboard = item_view(conn, user_id, at, *_view_parts(parts))
        elif code == callbacks.FILTERS:
            text, keyboard = _filters(conn, user_id, *_filter_parts(parts))
        else:
            text, keyboard = _list(conn, user_id, at, *_list_parts(parts))
    except (ValueError, NotFound):
        return gone
    # An edit without the keyboard would keep the old buttons.
    params = {"chat_id": message["chat"]["id"], "message_id": message["message_id"], "text": text}
    return Outgoing((Call("editMessageText", params | {"reply_markup": {"inline_keyboard": keyboard}}),))


def _money(conn: psycopg.Connection, user_id: uuid.UUID) -> str:
    with as_user(conn, user_id):
        totals = ledger.totals_in(conn, user_id)
        # Held money is not the user's: it has its own screen.
        held = {row.item_id for row in ledger.open_balances_in(conn, user_id) if row.direction == "held"}
        unknown = [item_id for item_id in totals.missing if item_id not in held]
        query = "SELECT title FROM item WHERE user_id = %s AND id = ANY(%s) ORDER BY created_at, id"
        titles = [title for (title,) in conn.execute(query, [user_id, unknown])]
    # An advance returned in full stays open at zero; it is not money pending.
    sums = {key: amount for key, amount in totals.sums.items() if key[0] != "held" and amount}
    return screen_text.money_screen(sums, titles)


_MONEY_SCREENS = {"dinero": _money}


def _week(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, holidays: Mapping[date, str]) -> str:
    with as_user(conn, user_id):
        week = availability.week_in(conn, user_id, at, holidays)
        zone = calendar_store.zone_of(conn, user_id)
    days = {kind: [(day.first_day, day.last_day) for day in week.days if day.kind == kind] for kind in ("off", "work")}
    return screen_text.week_screen(
        week.blocks,
        days_off=days["off"],
        work_days=days["work"],
        trips=[(trip.first_day, trip.last_day) for trip in week.trips],
        holiday=week.next_holiday,
        this_year=at.astimezone(zone).year,
    )


def _settings(conn: psycopg.Connection, user_id: uuid.UUID) -> str:
    with as_user(conn, user_id):
        zone = calendar_store.zone_of(conn, user_id)
        values = [
            (setting.key, settings.registry.value(conn, user_id, setting.key))
            for setting in settings.registry.settings()
        ]
    return screen_text.settings_screen(zone.key, values)


def place_in(keyboard: layout.Keyboard) -> list[str]:
    """The list, filter and page a view came from, read from the «Volver» of its buttons or of a menu's."""
    for button in (button for row in keyboard for button in row):
        code, parts = callbacks.unpack(button.get("callback_data", ""))
        if code in (callbacks.LIST, callbacks.VIEW):
            place = parts if code == callbacks.LIST else parts[1:]
            try:
                _list_parts(place)
            except ValueError:
                continue
            return place
    return list(_FIRST_PLACE)


def _list_parts(parts: list[str]) -> tuple[str, tuple[str, uuid.UUID] | None, int]:
    """The list, its filter and its page. Raises ValueError for anything a button of ours does not hold."""
    kind, by, entry_id, page = parts
    if kind not in _COMMANDS.values():
        raise ValueError("no such list")
    filtered = None
    if by or entry_id:
        # Only «Pendientes» takes a filter.
        if by not in screen_text.FILTER_NOUNS or kind != callbacks.PENDING_LIST:
            raise ValueError("no such filter")
        filtered = (by, callbacks.to_id(entry_id))
    return kind, filtered, _page_number(page)


def _filter_parts(parts: list[str]) -> tuple[str, int]:
    """The kind of filter being chosen and the page. Raises ValueError like `_list_parts`."""
    by, page = parts
    if by not in screen_text.FILTER_NOUNS:
        raise ValueError("no such filter")
    return by, _page_number(page)


def _view_parts(parts: list[str]) -> tuple[uuid.UUID, list[str]]:
    """The item and the list parts to go back to. Raises ValueError like `_list_parts`."""
    item_id, *place = parts
    _list_parts(place)
    return callbacks.to_id(item_id), place


def _page_number(text: str) -> int:
    number = callbacks.to_int(text)
    if not number:
        raise ValueError("pages count from 1")
    return number


def _filters(conn: psycopg.Connection, user_id: uuid.UUID, by: str, requested: int) -> tuple[str, layout.Keyboard]:
    with as_user(conn, user_id):
        size = settings.registry.value(conn, user_id, PAGE_SIZE_KEY)
        entries = lists.entries_in(conn, user_id, screen_text.FILTER_NOUNS[by])
    page = screen_text.page_of(requested, len(entries), size)
    return screen_text.filter_screen(by, entries[page.offset : page.offset + size], page)


def _held(conn: psycopg.Connection, user_id: uuid.UUID, requested: int) -> tuple[str, layout.Keyboard]:
    """One page of the money kept for others, an item a row: one person has one open `held` item per currency."""
    with as_user(conn, user_id):
        size = settings.registry.value(conn, user_id, PAGE_SIZE_KEY)
        balances = [row for row in ledger.open_balances_in(conn, user_id) if row.direction == "held"]
        page = screen_text.page_of(requested, len(balances), size)
        shown = balances[page.offset : page.offset + size]
        # A money item has one counterparty at most.
        query = (
            "SELECT i.id, coalesce(p.name, i.title) FROM item AS i"
            " LEFT JOIN item_person AS ip"
            " ON ip.user_id = i.user_id AND ip.item_id = i.id AND ip.role = 'counterparty'"
            " LEFT JOIN person AS p ON p.user_id = ip.user_id AND p.id = ip.person_id"
            " WHERE i.user_id = %s AND i.id = ANY(%s)"
        )
        names = dict(conn.execute(query, [user_id, [row.item_id for row in shown]]).fetchall())
    rows = [
        screen_text.Held(row.item_id, names[row.item_id], row.currency, None if row.missing else row.outstanding)
        for row in shown
    ]
    return screen_text.held_screen(rows, page)


def _list(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    kind: str,
    filtered: tuple[str, uuid.UUID] | None,
    requested: int,
) -> tuple[str, layout.Keyboard]:
    if kind == callbacks.HELD_LIST:
        return _held(conn, user_id, requested)
    with as_user(conn, user_id):
        size = settings.registry.value(conn, user_id, PAGE_SIZE_KEY)
        zone = calendar_store.zone_of(conn, user_id)
        shown_filter, narrowed = None, {}
        if filtered:
            by, entry_id = filtered
            noun = screen_text.FILTER_NOUNS[by]
            entries = lists.entries_in(conn, user_id, noun, archived=True)
            name = next((entry.name for entry in entries if entry.id == entry_id), None)
            shown_filter = screen_text.Filter(by, entry_id, name)
            narrowed = {f"{noun}_id": entry_id}
        if kind == callbacks.TODAY_LIST:
            count = views.count_today_in(conn, user_id, at, without_held=True)
            page = screen_text.page_of(requested, count, size)
            rows = views.today_in(conn, user_id, at, without_held=True, limit=size, offset=page.offset)
        else:
            state = "closed" if kind == callbacks.DONE_LIST else "open"
            # Held money is left out of the open items only.
            count = views.count_in(conn, user_id, state=state, without_held=True, **narrowed)
            page = screen_text.page_of(requested, count, size)
            rows = views.listing_in(
                conn, user_id, at, state=state, without_held=True, limit=size, offset=page.offset, **narrowed
            )
    today = at.astimezone(zone).date()
    return screen_text.list_screen(kind, rows, page, zone=zone, today=today, filtered=shown_filter)


def item_view(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    place: list[str],
    undo: uuid.UUID | None = None,
    undo_snooze: int | None = None,
) -> tuple[str, layout.Keyboard]:
    """An item's view. `undo` is a completion that left it open, `undo_snooze` the revision a snooze just made."""
    with as_user(conn, user_id):
        return item_view_in(conn, user_id, at, item_id, place, undo, undo_snooze)


def item_view_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    place: list[str],
    undo: uuid.UUID | None = None,
    undo_snooze: int | None = None,
) -> tuple[str, layout.Keyboard]:
    view = views.get_in(conn, user_id, item_id)
    zone = calendar_store.zone_of(conn, user_id)
    # `balance_in` refuses an item without a money record.
    balance = ledger.balance_in(conn, user_id, item_id) if ledger.has_money_in(conn, user_id, item_id) else None
    rhythm = follow_up.rhythm_in(conn, user_id, item_id)
    rules = calendar_store.item_rules_in(conn, user_id, item_id)
    reminder, done_count, skip_day, money = None, 0, None, False
    if view.item.state == "open":
        reminder = follow_up.next_reminder_in(conn, user_id, item_id)
        done_count = line_facts.done_count(conn, user_id, item_id)
        money = view_money.offered_in(conn, user_id, item_id)
        # Each unpaid date of a bill stays owed, so money is never skipped.
        if rhythm.repeat and balance is None:
            occurrence = occurrences.occurrence_of(conn, user_id, item_id)
            skip_day = occurrence.day if occurrence else None
    return screen_text.item_screen(
        view,
        balance=balance,
        pace=rhythm.pace,
        repeat=rhythm.repeat,
        reminder=reminder,
        overdue=views.is_overdue(view.item, zone.key, at),
        zone=zone,
        this_year=at.astimezone(zone).year,
        place=place,
        done_count=done_count,
        undo=undo,
        undo_snooze=undo_snooze,
        skip_day=skip_day,
        turn_anchor=rhythm.turns[1] if rhythm.turns else None,
        moment=rules.moment,
        needs_home=rules.needs_home,
        on_ignore=rhythm.on_ignore,
        turn_days=rhythm.turns[0] if rhythm.turns else None,
        awaited_title=item_taps.item_title(conn, user_id, rhythm.awaited_id) if rhythm.awaited_id else None,
        money=money,
    )


def snoozed_view(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    place: list[str],
    revision: int,
) -> tuple[str, layout.Keyboard]:
    """The view after the snooze that made `revision`: keep or drop if it is due, else the view with its undo."""
    with as_user(conn, user_id):
        return snoozed_view_in(conn, user_id, at, item_id, place, revision)


def snoozed_view_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    place: list[str],
    revision: int,
) -> tuple[str, layout.Keyboard]:
    standing = follow_up.standing_snooze_in(conn, user_id, item_id, at)
    if standing and standing.ask and standing.revision == revision:
        title = item_taps.item_title(conn, user_id, item_id)
        occurrence = occurrences.occurrence_of(conn, user_id, item_id)
        day = occurrence.day.toordinal() if occurrence else 0
        keyboard = view_edit_text.keep_or_drop(item_id, revision, day, place)
        return f"{title}\n{layout.say('ask')}", keyboard
    return item_view_in(conn, user_id, at, item_id, place, undo_snooze=revision)
