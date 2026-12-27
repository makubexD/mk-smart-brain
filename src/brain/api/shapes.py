"""The JSON of the answers, and the paging of the lists (spec-api.md section 4)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any

from fastapi import Depends, Query, Request

from brain.items import At, Day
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
