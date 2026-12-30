"""The JSON of the answers, and the paging of the lists (spec-api.md section 4)."""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import Depends, Query, Request
from pydantic import BeforeValidator

from brain.availability import DayEntry, ReviewEntry, TripEntry
from brain.capture import Answer
from brain.capture_store import Stored
from brain.channel import Link
from brain.follow_up import Rhythm
from brain.items import At, Day
from brain.ledger import Balance, Entry, OpenBalance
from brain.lists import Entry as Named
from brain.messages import Contact
from brain.money_actions import HeldBalance
from brain.schedule import Block
from brain.views import Item

_LAST_OFFSET = 2**63 - 1  # the largest the database takes
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _written_as_a_day(value: str) -> str:
    # Pydantic also takes a number of seconds and a date with a time.
    if not _DAY.fullmatch(value):
        raise ValueError("a date is YYYY-MM-DD")
    return value


# A date of a request.
Date = Annotated[date, BeforeValidator(_written_as_a_day)]


@dataclass(frozen=True)
class Page:
    limit: int
    offset: int


def page(
    request: Request,
    limit: Annotated[int | None, Query(ge=1)] = None,
    offset: Annotated[int, Query(ge=0, le=_LAST_OFFSET)] = 0,
) -> Page:
    """The part of a list the request asks for. `ValueError` above the largest `limit` of the settings."""
    settings = request.app.state.settings
    if limit is None:
        return Page(settings.list_limit, offset)
    if limit > settings.list_limit_max:
        raise ValueError("the limit is above the maximum")
    return Page(limit, offset)


Paging = Annotated[Page, Depends(page)]


def part[T](entries: Sequence[T], asked: Page) -> Sequence[T]:
    """The asked page of a list read whole."""
    return entries[asked.offset : asked.offset + asked.limit]


def listed(entries: Sequence[dict[str, Any]], total: int, asked: Page) -> dict[str, Any]:
    return {"items": list(entries), "total": total, "limit": asked.limit, "offset": asked.offset}


def version(updated_at: datetime) -> str:
    """What a change to an item has to send back."""
    return updated_at.isoformat()


def date_of(value: Day | At) -> dict[str, str]:
    if isinstance(value, At):
        return {"at": value.instant.isoformat()}
    return {"first": value.first.isoformat(), "last": value.last.isoformat()}


def item(found: Item) -> dict[str, Any]:
    """An item as a list gives it."""
    return {
        "id": str(found.id),
        "version": version(found.updated_at),
        "title": found.title,
        "state": found.state,
        "dates": {role: date_of(value) for role, value in found.dates.items()},
        "urgent": found.urgent,
        "private": found.is_private,
        "overdue": found.overdue,
        "category_id": None if found.category_id is None else str(found.category_id),
        "project_id": None if found.project_id is None else str(found.project_id),
        "people": [{"id": str(person_id), "role": role} for person_id, role in found.people],
    }


def block(found: Block) -> dict[str, Any]:
    return {
        "kind": found.kind,
        "weekdays": list(found.weekdays),
        "starts": f"{found.starts:%H:%M}",
        "ends": f"{found.ends:%H:%M}",
    }


def day_change(found: DayEntry) -> dict[str, str]:
    """A day off or worked. Its note is never in an answer."""
    return {
        "id": str(found.id),
        "kind": found.kind,
        "first_day": found.first_day.isoformat(),
        "last_day": found.last_day.isoformat(),
    }


def trip(found: TripEntry) -> dict[str, str]:
    """A trip. Its name is never in an answer."""
    return {"id": str(found.id), "first_day": found.first_day.isoformat(), "last_day": found.last_day.isoformat()}


def review_entry(part: str, found: ReviewEntry) -> dict[str, Any]:
    """An open item of a trip's review, and the part it is in."""
    due = None if found.due is None else {"first": found.due[0].isoformat(), "last": found.due[1].isoformat()}
    return {"part": part, "item_id": str(found.item_id), "title": found.title, "due": due}


def amount(value: Decimal | None) -> str | None:
    """Money is a string, never a float."""
    return None if value is None else f"{value:f}"


def _outstanding(found: Balance | OpenBalance | HeldBalance) -> str | None:
    # With no entry the amount is unknown rather than zero.
    return None if found.missing else amount(found.outstanding)


def money(balance: Balance, revision: int) -> dict[str, Any]:
    """`revision` is what a change sends back as `seen`."""
    return {
        "direction": balance.direction,
        "currency": balance.currency,
        "outstanding": _outstanding(balance),
        "missing": balance.missing,
        "agreed_total": amount(balance.agreed_total),
        "left_to_pay": amount(balance.left_to_pay),
        "usual_amount": amount(balance.usual_amount),
        "revision": revision,
    }


def entry(found: Entry) -> dict[str, Any]:
    return {
        "id": str(found.id),
        "type": found.entry_type,
        "amount": amount(found.amount),
        "currency": found.currency,
        "occurred_on": found.occurred_on.isoformat(),
        "recorded_at": found.recorded_at.isoformat(),
        "reverses_entry_id": None if found.reverses_entry_id is None else str(found.reverses_entry_id),
        "reversed": found.reversed,
    }


def person(contact: Contact, links: Sequence[Link]) -> dict[str, Any]:
    return {
        "id": str(contact.person_id),
        "role": contact.role,
        "name": contact.name,
        "links": [{"kind": link.kind, "url": link.url} for link in links],
    }


def linked(found: Item) -> dict[str, str]:
    return {"id": str(found.id), "title": found.title, "state": found.state}


def rhythm(found: Rhythm) -> dict[str, Any]:
    return {
        "pace": None if found.pace is None else dict(zip(("every", "unit"), found.pace, strict=True)),
        "repeat": None
        if found.repeat is None
        else dict(zip(("every", "unit", "up_to", "from"), found.repeat, strict=True)),
        "turns": None if found.turns is None else {"days": found.turns[0], "anchor": found.turns[1].isoformat()},
        "on_ignore": found.on_ignore,
        "waits_for": None if found.awaited_id is None else str(found.awaited_id),
    }


def total(direction: str, currency: str, summed: Decimal) -> dict[str, Any]:
    return {"direction": direction, "currency": currency, "amount": amount(summed)}


def open_balance(found: OpenBalance) -> dict[str, Any]:
    return {
        "item_id": str(found.item_id),
        "direction": found.direction,
        "currency": found.currency,
        "outstanding": _outstanding(found),
        "missing": found.missing,
    }


def held(found: HeldBalance) -> dict[str, Any]:
    return {
        "item_id": str(found.item_id),
        "name": found.name,
        "currency": found.currency,
        "outstanding": _outstanding(found),
        "missing": found.missing,
    }


def named(found: Named) -> dict[str, Any]:
    """A category, project or person."""
    return {"id": str(found.id), "name": found.name, "also_called": found.also_called}


def listed_person(found: Named) -> dict[str, Any]:
    return named(found) | {"phone": found.phone, "telegram_username": found.telegram_username, "note": found.note}


def _id(value: uuid.UUID | None) -> str | None:
    return None if value is None else str(value)


def captured_part(found: Stored) -> dict[str, Any]:
    """A part of a captured message, as a confirm or a removal names it."""
    return {
        "id": str(found.id),
        "kind": found.kind,
        "status": found.status,
        "item_id": _id(found.item_id),
        # Whether the person was new is left out: it would tell that a name was saved before, by a private item too.
        "value": {key: value for key, value in found.value.items() if key not in ("made", "restored")},
    }


def answer(found: Answer) -> dict[str, Any]:
    """What a question gets."""
    rows = [
        {
            "currency": row.currency,
            "amount": amount(row.amount),
            "item_id": _id(row.item_id),
            "person_id": _id(row.person_id),
        }
        for row in found.rows
    ]
    return {"answer": found.kind, "person_id": _id(found.person_id), "rows": rows}
