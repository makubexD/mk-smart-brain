"""What a tap and a typed answer of «Viaje» do. `availability` says what a trip and its review may be."""

import uuid
from datetime import date, datetime
from functools import partial

import psycopg

from brain import (
    availability,
    calendar_store,
    callbacks,
    layout,
    prompts,
    read_answers,
    screen_text,
    settings,
    states,
    trip_text,
)  # fmt: skip
from brain.db.session import as_user
from brain.errors import NeedsConfirmation, NotFound
from brain.outgoing import Outgoing, edit

# A page in a button has so many digits at most, so «Pausar» fits.
_PAGE_DIGITS = 4
# What a number of the review carries: whether the item pauses on trips.
_CHOICES = {"1": True, "0": False}


def tap(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, parts: list[str], message: dict) -> Outgoing:
    """What the tapped message turns into."""
    gone = Outgoing(toast=layout.say("gone"))
    with as_user(conn, user_id):
        match parts:
            case [callbacks.TRIP_LIST]:
                screen = _list_in(conn, user_id, at)
            case [callbacks.NEW_TRIP]:
                return Outgoing(asks=(prompts.Question("trip_days", trip_text.say("ask")),))
            case [callbacks.SHOW_TRIP | callbacks.CHANGE_TRIP | callbacks.REMOVE_TRIP as action, packed]:
                trip = _named(conn, user_id, at, packed)
                if trip is None:
                    return gone
                if action == callbacks.CHANGE_TRIP:
                    question = prompts.Question("trip_days", trip_text.say("ask"), trip_id=trip.id)
                    return Outgoing(asks=(question,))
                if action == callbacks.SHOW_TRIP:
                    screen = _trip_screen(conn, user_id, at, trip)
                else:
                    availability.remove_trip_in(conn, user_id, at, trip.id)
                    screen = _list_in(conn, user_id, at)
            case [callbacks.REVIEW, packed, page]:
                trip, number = _named(conn, user_id, at, packed), _page(page)
                if trip is None or number is None:
                    return gone
                screen = _review_screen(conn, user_id, at, trip, number)
            case [callbacks.SET_HOME, packed, item, choice, page] if choice in _CHOICES:
                screen = _set_home(conn, user_id, at, packed, item, _CHOICES[choice], page)
            case [callbacks.PAUSE, packed, item, day, page] if day.isdecimal():
                screen = _set_home(conn, user_id, at, packed, item, True, page, confirmed_day=int(day))
            case _:
                return gone
    if screen is None:
        return gone
    return Outgoing((edit(message, *screen),))


def answer_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    trip_id: uuid.UUID | None,
    text: str,
    said_at: datetime,
) -> None:
    """Add the typed trip, or with `trip_id` move that one. Raises ValueError for no date and for one that is over,
    NotFound for a trip that ended since the question. Moving a trip to the days of another raises ValueError too.
    """
    days = _typed_days(conn, user_id, text, said_at)
    if days is None or days[1] < _today(conn, user_id, at):
        raise ValueError("not a day to come")
    if trip_id is None:
        availability.add_trip_in(conn, user_id, at, *days)
        return
    trip = _coming(conn, user_id, at).get(trip_id)
    if trip is None:
        raise NotFound
    if any((other.first_day, other.last_day) == days for other in _coming(conn, user_id, at).values() if other != trip):
        raise ValueError("another trip has those days")
    availability.edit_trip_in(conn, user_id, at, trip.id, *days, trip.name)


def answered_screen_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    trip_id: uuid.UUID | None,
    text: str,
    said_at: datetime,
) -> tuple[str, layout.Keyboard] | None:
    """The review of the trip an answer added or moved; None when the trip is gone."""
    if trip_id is None:
        days = _typed_days(conn, user_id, text, said_at)
        return None if days is None else review_of_days_in(conn, user_id, at, *days)
    trip = _coming(conn, user_id, at).get(trip_id)
    return None if trip is None else _review_screen(conn, user_id, at, trip, 1)


def review_of_days_in(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, first_day: date, last_day: date
) -> tuple[str, layout.Keyboard] | None:
    """The review of the coming trip of those two days; None when there is none."""
    days = (first_day, last_day)
    trip = next((each for each in _coming(conn, user_id, at).values() if (each.first_day, each.last_day) == days), None)
    return None if trip is None else _review_screen(conn, user_id, at, trip, 1)


def _typed_days(conn: psycopg.Connection, user_id: uuid.UUID, text: str, said_at: datetime) -> tuple[date, date] | None:
    return read_answers.days(text, said_at, calendar_store.zone_of(conn, user_id))


def _today(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime) -> date:
    return at.astimezone(calendar_store.zone_of(conn, user_id)).date()


def _coming(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime) -> dict[uuid.UUID, availability.TripEntry]:
    """The trips not over yet, the soonest first."""
    # The holidays do not change which trips there are.
    return {trip.id: trip for trip in availability.week_in(conn, user_id, at, {}).trips}


def _named(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, packed: str) -> availability.TripEntry | None:
    """The trip the button names, while it is still coming."""
    try:
        trip_id = callbacks.to_id(packed)
    except ValueError:
        return None
    return _coming(conn, user_id, at).get(trip_id)


def _list_in(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime) -> tuple[str, layout.Keyboard]:
    """A page of the soonest trips."""
    size = settings.registry.value(conn, user_id, screen_text.PAGE_SIZE_KEY)
    trips = list(_coming(conn, user_id, at).values())[:size]
    entries = [(trip.first_day, trip.last_day, trip.id) for trip in trips]
    return trip_text.list_screen(entries, _today(conn, user_id, at).year)


def _trip_screen(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, trip: availability.TripEntry
) -> tuple[str, layout.Keyboard]:
    return trip_text.trip_screen(trip.first_day, trip.last_day, trip.id, _today(conn, user_id, at).year)


def _page(text: str) -> int | None:
    """The page a button names; None for what no button of ours holds."""
    if len(text) <= _PAGE_DIGITS and text.isdecimal() and int(text):
        return int(text)
    return None


def _rows(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, trip_id: uuid.UUID) -> list[trip_text.Row]:
    """The open items, in the order the review shows them."""
    review = availability.review_in(conn, user_id, at, trip_id)
    parts = (
        (trip_text.DUE_INSIDE, review.due_inside),
        (trip_text.PAUSED, review.paused),
        (trip_text.CONTINUES, review.continues),
    )
    return [trip_text.Row(part, entry.item_id, entry.title, entry.due) for part, entries in parts for entry in entries]


def _review_screen(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, trip: availability.TripEntry, number: int
) -> tuple[str, layout.Keyboard]:
    rows = _rows(conn, user_id, at, trip.id)
    size = settings.registry.value(conn, user_id, screen_text.PAGE_SIZE_KEY)
    page = screen_text.page_of(number, len(rows), size)
    shown = rows[page.offset : page.offset + size]
    this_year = _today(conn, user_id, at).year
    return trip_text.review_screen(trip.first_day, trip.last_day, trip.id, shown, page, this_year)


def _set_home(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    packed: str,
    item: str,
    needs_home: bool,
    page: str,
    *,
    confirmed_day: int | None = None,
) -> tuple[str, layout.Keyboard] | None:
    """Set whether an open item pauses, and give the review or the question before pausing a dated one.

    `confirmed_day` is the due's day as «Pausar» showed it. None for a button that names nothing now.
    """
    trip, number = _named(conn, user_id, at, packed), _page(page)
    if trip is None or number is None:
        return None
    try:
        item_id = callbacks.to_id(item)
    except ValueError:
        return None
    row = next((each for each in _rows(conn, user_id, at, trip.id) if each.item_id == item_id), None)
    if row is None:
        return None
    set_home = partial(availability.set_needs_home_in, conn, user_id, at, item_id, needs_home, trip.id)
    try:
        set_home()
    except NeedsConfirmation as asked:
        due = asked.due
        if confirmed_day is not None:
            # Read again under the lock, so the day cannot change before the confirmed call.
            states.lock_item(conn, user_id, item_id)
            due = calendar_store.due_of(conn, user_id, item_id) or due
        if confirmed_day != due[1].toordinal():
            this_year = _today(conn, user_id, at).year
            return trip_text.confirm_screen(trip.id, item_id, row.title, due[1], number, this_year)
        set_home(confirm=True)
    return _review_screen(conn, user_id, at, trip, number)
