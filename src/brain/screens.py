"""What each command and screen button shows (spec-telegram.md section 5)."""

import uuid
from collections.abc import Mapping
from datetime import date, datetime

import psycopg

from brain import calendar_store, callbacks, layout, lists, screen_text, settings, views
from brain.db.session import as_user
from brain.outgoing import Call, Outgoing, say

PAGE_SIZE_KEY = "list_page_size"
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
_COMMANDS = {"hoy": callbacks.TODAY_LIST, "pendientes": callbacks.PENDING_LIST}


def command(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    name: str,
    chat_id: int,
    holidays: Mapping[date, str],
) -> Outgoing:
    """What `/name` shows; a name that is no command shows the help."""
    kind = _COMMANDS.get(name)
    if kind is None:
        return Outgoing((say(chat_id, layout.say("help")),))
    text, keyboard = _list(conn, user_id, at, kind, None, 1)
    return Outgoing((say(chat_id, text, keyboard),))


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
    # shortcut: an item's view (plan step 6) is not built yet.
    if code == callbacks.VIEW:
        return gone
    try:
        if code == callbacks.FILTERS:
            text, keyboard = _filters(conn, user_id, *_filter_parts(parts))
        else:
            text, keyboard = _list(conn, user_id, at, *_list_parts(parts))
    except ValueError:
        return gone
    # An edit without the keyboard would keep the old buttons.
    params = {"chat_id": message["chat"]["id"], "message_id": message["message_id"], "text": text}
    return Outgoing((Call("editMessageText", params | {"reply_markup": {"inline_keyboard": keyboard}}),))


def _list_parts(parts: list[str]) -> tuple[str, tuple[str, uuid.UUID] | None, int]:
    """The list, its filter and its page. Raises ValueError for anything a button of ours does not hold."""
    kind, by, entry_id, page = parts
    if kind not in _COMMANDS.values():
        raise ValueError("no such list")
    filtered = None
    if by or entry_id:
        # «Hoy» takes no filter.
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


def _list(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    kind: str,
    filtered: tuple[str, uuid.UUID] | None,
    requested: int,
) -> tuple[str, layout.Keyboard]:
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
            count = views.count_in(conn, user_id, without_held=True, **narrowed)
            page = screen_text.page_of(requested, count, size)
            rows = views.listing_in(
                conn, user_id, at, without_held=True, limit=size, offset=page.offset, **narrowed
            )
    today = at.astimezone(zone).date()
    return screen_text.list_screen(kind, rows, page, zone=zone, today=today, filtered=shown_filter)
