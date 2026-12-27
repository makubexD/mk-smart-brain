"""The JSON of the answers, and the paging of the lists (spec-api.md section 4)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import Depends, Query, Request

from brain.channel import Link
from brain.follow_up import Rhythm
from brain.items import At, Day
from brain.ledger import Balance, Entry
from brain.messages import Contact
from brain.views import Item

_LAST_OFFSET = 2**63 - 1  # the largest the database takes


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


def amount(value: Decimal | None) -> str | None:
    """Money is a string, never a float."""
    return None if value is None else f"{value:f}"


def money(balance: Balance) -> dict[str, Any]:
    return {
        "direction": balance.direction,
        "currency": balance.currency,
        # With no entry the amount is unknown rather than zero.
        "outstanding": None if balance.missing else amount(balance.outstanding),
        "missing": balance.missing,
        "agreed_total": amount(balance.agreed_total),
        "left_to_pay": amount(balance.left_to_pay),
        "usual_amount": amount(balance.usual_amount),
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
        "repeat": None if found.repeat is None else dict(zip(("every", "unit", "up_to"), found.repeat, strict=True)),
        "turns": None if found.turns is None else {"days": found.turns[0], "anchor": found.turns[1].isoformat()},
        "on_ignore": found.on_ignore,
        "waits_for": None if found.awaited_id is None else str(found.awaited_id),
    }
