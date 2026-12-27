"""A public and a private item, each with everything a read could give away. Later steps reuse it.

`shown` and `hidden` are linked. `waiting` is public, waits for `hidden`, and both of them name it without a link.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from brain import follow_up, items, ledger, lists


@dataclass(frozen=True)
class Side:
    item: uuid.UUID
    person: uuid.UUID
    project: uuid.UUID
    category: uuid.UUID


@dataclass(frozen=True)
class Data:
    shown: Side
    hidden: Side  # its item is private, and nothing else uses its names
    waiting: uuid.UUID  # «Llamar», undated


def make(conn, user_id, at: datetime) -> Data:
    """Both sides are due on the day of `at`."""
    due = {"due": items.Day(at.date(), at.date())}

    def side(title, person, project, category, amount, **fields):
        ids = {
            kind: lists.add(conn, user_id, kind, name)
            for kind, name in (("person", person), ("project", project), ("category", category))
        }
        item_id = items.create(
            conn,
            user_id,
            at,
            title,
            note="Antes de Llamar",
            project_id=ids["project"],
            category_id=ids["category"],
            people=[(ids["person"], "counterparty")],
            dates=due,
            **fields,
        ).item_id
        ledger.set_money(conn, user_id, item_id, at, "owe", "PEN")
        ledger.record(conn, user_id, item_id, at, "principal", Decimal(amount), f"test:{item_id}")
        return Side(item_id, ids["person"], ids["project"], ids["category"])

    shown = side("Pagar luz", "Ana", "Obra", "Casa", "100")
    hidden = side("Cita médica", "Rosa", "Salud", "Cuidado", "30", is_private=True)
    items.link(conn, user_id, shown.item, at, hidden.item)
    waiting = items.create(conn, user_id, at, "Llamar").item_id
    follow_up.set_wait(conn, user_id, waiting, at, hidden.item)
    return Data(shown, hidden, waiting)


def add_held(conn, user_id, at: datetime, data: Data) -> tuple[uuid.UUID, uuid.UUID]:
    """Money kept for the person of each side, the hidden one's on a private item. The shown id comes first."""

    def held(title, person, amount, **fields):
        item_id = items.create(conn, user_id, at, title, people=[(person, "counterparty")], **fields).item_id
        ledger.set_money(conn, user_id, item_id, at, "held", "PEN")
        ledger.record(conn, user_id, item_id, at, "principal", Decimal(amount), f"test:{item_id}")
        return item_id

    return (
        held("Guardar para Ana", data.shown.person, "50"),
        held("Guardar para Rosa", data.hidden.person, "20", is_private=True),
    )
