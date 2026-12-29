"""The `capture_part` table, and what the parser may know of the user. Each runs inside `as_user`."""

import re
import uuid
from dataclasses import dataclass, field, replace
from decimal import Decimal

from psycopg import Connection
from psycopg.types.json import Jsonb

from brain import ledger, lists, settings, words  # noqa: F401  `ledger` declares `default_currency`
from brain.errors import NotFound
from brain.parse import Known

_COLUMNS = "id, source_key, item_id, ordinal, kind, value, spans, status"


@dataclass(frozen=True)
class Stored:
    """A part as it is saved."""

    id: uuid.UUID
    source_key: str = field(repr=False)
    item_id: uuid.UUID | None
    ordinal: int
    kind: str
    value: dict = field(repr=False)
    spans: tuple
    status: str


def _stored(row):
    return Stored(*row[:6], tuple(tuple(span) for span in row[6]), row[7])


def add_in(conn, user_id, at, source_key, item_id, parts, first_ordinal=0):
    """Save the (part, status) pairs of one message, in their order, and return them as saved.

    `first_ordinal` is for a second call on the same message.
    """
    added = []
    query = (
        f"INSERT INTO capture_part (user_id, created_at, {_COLUMNS}) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"  # noqa: S608  the column list is a constant
    )
    for ordinal, (part, status) in enumerate(parts, first_ordinal):
        stored = Stored(uuid.uuid4(), source_key, item_id, ordinal, part.kind, part.value, part.spans, status)
        row = [stored.id, source_key, item_id, ordinal, part.kind, Jsonb(part.value), Jsonb(part.spans), status]
        conn.execute(query, [user_id, at, *row])
        added.append(stored)
    return added


def parts_in(conn, user_id, source_key, lock=False):
    """The parts of one message in order, locked for the transaction when asked."""
    query = f"SELECT {_COLUMNS} FROM capture_part WHERE user_id = %s AND source_key = %s ORDER BY ordinal"  # noqa: S608  the column list is a constant
    if lock:
        query += " FOR UPDATE"
    return [_stored(row) for row in conn.execute(query, [user_id, source_key])]


def part_in(conn, user_id, part_id):
    query = f"SELECT {_COLUMNS} FROM capture_part WHERE user_id = %s AND id = %s"  # noqa: S608  the column list is a constant
    row = conn.execute(query, [user_id, part_id]).fetchone()
    if not row:
        raise NotFound("no such part")
    return _stored(row)


def set_status_in(conn, user_id, part_id, status):
    conn.execute("UPDATE capture_part SET status = %s WHERE user_id = %s AND id = %s", [status, user_id, part_id])


def offered_amounts_in(conn: Connection, user_id: uuid.UUID, item_ids: list[uuid.UUID]) -> dict[uuid.UUID, Decimal]:
    """The amount each of the items was captured with and still waits for a tap.

    No private item is left out: pass only ids the caller may see.
    """
    query = (
        "SELECT item_id, value->>'amount' FROM capture_part"
        " WHERE user_id = %s AND item_id = ANY(%s) AND kind = 'amount' AND status = 'offered'"
    )
    return {item_id: Decimal(amount) for item_id, amount in conn.execute(query, [user_id, item_ids])}


def visible_parts_in(conn: Connection, user_id: uuid.UUID, parts: list[Stored]) -> list[Stored]:
    """The parts as one who may not see private items gets them.

    A part on a private item, waiting for one, or filing under a project or category only private items use, is left
    out. Private items and the people only they use leave its lists, and a part with an emptied list is left out too.
    """
    named = set()
    for part in parts:
        named |= {part.item_id} - {None}
        named |= {uuid.UUID(each["item_id"]) for each in part.value.get("items", ())}
        if part.kind == "wait":
            named.add(uuid.UUID(part.value["item_id"]))
    query = "SELECT id FROM item WHERE user_id = %s AND id = ANY(%s) AND is_private"
    private = {str(row[0]) for row in conn.execute(query, [user_id, list(named)])}
    visible = {
        kind: {str(each.id) for each in lists.entries_in(conn, user_id, kind, archived=True, see_private=False)}
        for kind in ("person", "project", "category")
    }

    shown = []
    for part in parts:
        value = dict(part.value)
        if "items" in value:
            value["items"] = [each for each in value["items"] if each["item_id"] not in private]
        if "people" in value:
            value["people"] = [each for each in value["people"] if each in visible["person"]]
        hidden = str(part.item_id) in private or (part.kind == "wait" and value["item_id"] in private)
        if part.kind in ("project", "category"):
            hidden = hidden or value[part.kind] not in visible[part.kind]
        if not hidden and value.get("items", True) and value.get("people", True):
            shown.append(replace(part, value=value))
    return shown


def _pay_items(conn, user_id, see_private):
    """The open repeating items whose title or other name has a pay word."""
    pay = words.any_of(words.load()["wait"]["item"])
    query = (
        "SELECT i.id, i.title, i.also_called FROM item AS i"
        " JOIN follow_up AS f ON f.user_id = i.user_id AND f.item_id = i.id"
        " WHERE i.user_id = %s AND i.state = 'open' AND f.repeat_every IS NOT NULL AND (%s OR NOT i.is_private)"
        " ORDER BY i.created_at, i.id"
    )
    return [
        item_id
        for item_id, title, also_called in conn.execute(query, [user_id, see_private])
        if any(re.search(rf"(?<!\w){pay}(?!\w)", words.fold(name)) for name in (title, *also_called))
    ]


def known_in(conn, user_id, *, see_private=True):
    """The user's live people and projects, their categories, the pay item and the open `held` items.

    Without `see_private`, private items and the names only they use are not known. The work words stay: they file
    nothing under the category.
    """

    def rows(query, *params):
        return conn.execute(query, [user_id, *params]).fetchall()

    def offered(kind, found):
        if see_private:
            return found
        visible = {entry.id for entry in lists.entries_in(conn, user_id, kind, archived=True, see_private=False)}
        return [row for row in found if row[0] in visible]

    people = rows("SELECT id, name, also_called FROM person WHERE user_id = %s AND archived_at IS NULL ORDER BY name")
    projects = rows(
        "SELECT id, name, also_called FROM project WHERE user_id = %s AND archived_at IS NULL ORDER BY name"
    )
    categories = rows("SELECT id, name, also_called FROM category WHERE user_id = %s ORDER BY name")
    # The category whose words mean the item is for working hours.
    work = lists.normalise(words.load()["moment"]["work_category"])
    held = rows(
        "SELECT i.id, p.person_id, m.currency FROM item AS i"
        " JOIN money AS m ON m.user_id = i.user_id AND m.item_id = i.id AND m.direction = 'held'"
        " JOIN item_person AS p ON p.user_id = i.user_id AND p.item_id = i.id AND p.role = 'counterparty'"
        " WHERE i.user_id = %s AND i.state = 'open' AND (%s OR NOT i.is_private) ORDER BY i.created_at, i.id",
        see_private,
    )
    return Known(
        people=[(person_id, [name, *also_called]) for person_id, name, also_called in offered("person", people)],
        projects=[
            (project_id, each)
            for project_id, name, also_called in offered("project", projects)
            for each in (name, *also_called)
        ],
        categories=[(category_id, also_called) for category_id, _, also_called in offered("category", categories)],
        work_words=[
            word for _, name, also_called in categories if lists.normalise(name) == work for word in also_called
        ],
        currency=settings.registry.value(conn, user_id, "default_currency"),
        pay_items=_pay_items(conn, user_id, see_private),
        held=held,
    )
