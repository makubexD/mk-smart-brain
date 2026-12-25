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
_FILTER_NOUNS = {callbacks.BY_CATEGORY: "category", callbacks.BY_PROJECT: "project", callbacks.BY_PERSON: "person"}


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
    # shortcut: an item's view (plan step 6) and the filters (step 5) are not built yet.
    if code != callbacks.LIST:
        return gone
    try:
        kind, filtered, number = _list_parts(parts)
    except ValueError:
        return gone
    text, keyboard = _list(conn, user_id, at, kind, filtered, number)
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
        if by not in _FILTER_NOUNS or kind != callbacks.PENDING_LIST:
            raise ValueError("no such filter")
        filtered = (by, callbacks.to_id(entry_id))
    number = callbacks.to_int(page)
    if not number:
        raise ValueError("pages count from 1")
    return kind, filtered, number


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
            noun = _FILTER_NOUNS[by]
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
