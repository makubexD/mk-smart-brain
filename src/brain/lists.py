"""Categories, projects and people: the user's own lists (spec-items.md sections 2 and 6).

`kind` is "category", "project" or "person". Every operation is a pair: `name` opens the user's
transaction and `name_in` works inside one, so that operations can be combined.
"""

import tomllib
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import psycopg

from brain import outbox_store
from brain.clock import require_aware
from brain.db.session import as_user, require_user
from brain.errors import ArchivedName, NotFound, SeveralPeople

# The categories a new user starts with.
CATEGORIES = Path(__file__).parent / "data" / "categories.es.toml"

_COLUMNS = {
    "category": ("id", "name", "also_called"),
    "project": ("id", "name", "also_called", "archived_at"),
    "person": ("id", "name", "also_called", "archived_at", "phone", "telegram_username", "note"),
}
_ARCHIVABLE = ("project", "person")
# The items that use an entry `e`, up to the end of the subquery's WHERE: `u` is the item.
_USES = {
    "category": "item AS u WHERE u.user_id = e.user_id AND u.category_id = e.id",
    "project": "item AS u WHERE u.user_id = e.user_id AND u.project_id = e.id",
    "person": (
        "item_person AS p JOIN item AS u ON u.user_id = p.user_id AND u.id = p.item_id"
        " WHERE p.user_id = e.user_id AND p.person_id = e.id"
    ),
}
_DETAILS = ("phone", "telegram_username", "note")

# The longest a name, word or key may be, the longest any other text may be, and the most words of one entry.
MAX_NAME = 200
MAX_TEXT = 10_000
MAX_WORDS = 50


@dataclass(frozen=True)
class Entry:
    id: uuid.UUID
    # What the user wrote stays out of `repr`, so that logging an entry gives nothing away.
    name: str = field(repr=False)
    also_called: list[str] = field(repr=False)
    archived_at: datetime | None = None
    phone: str | None = field(default=None, repr=False)
    telegram_username: str | None = field(default=None, repr=False)
    note: str | None = field(default=None, repr=False)


def normalise(text):
    """What two spellings have in common: case, accents and extra spaces are dropped, but not the ñ."""
    kept = []
    for char in unicodedata.normalize("NFD", text.casefold()):
        enye = char == "\N{COMBINING TILDE}" and kept and kept[-1] == "n"
        if enye or not unicodedata.combining(char):
            kept.append(char)
    return " ".join(unicodedata.normalize("NFC", "".join(kept)).split())


def check_text(text, limit=MAX_TEXT):
    """`text` as given, if the database can store it. The error never quotes it."""
    if not isinstance(text, str) or len(text) > limit or any(c == "\0" or "\ud800" <= c <= "\udfff" for c in text):
        raise ValueError(f"not a text of at most {limit} characters that can be stored")
    return text


def clean_name(text, limit=MAX_NAME):
    """A required text as it is stored. Blank is refused."""
    cleaned = unicodedata.normalize("NFC", check_text(text, limit).strip())
    if not cleaned:
        raise ValueError("a name or word is blank")
    return cleaned


def clean_label(text):
    """A name or word as it is stored: one space between its parts."""
    return " ".join(clean_name(text).split())


def clean_optional(text):
    """Free text as it is stored: blank and None are None."""
    return unicodedata.normalize("NFC", check_text(text or "").strip()) or None


def clean_words(words):
    """The words as they are stored, each one once."""
    if isinstance(words, str):
        raise ValueError("the words must be a list")
    unique = {}
    for word in map(clean_label, words):
        unique.setdefault(word.casefold(), word)
    if len(unique) > MAX_WORDS:
        raise ValueError(f"at most {MAX_WORDS} words")
    return list(unique.values())


def add(conn, user_id, kind, name, words=()):
    with as_user(conn, user_id):
        return add_in(conn, user_id, kind, name, words)


def add_in(conn, user_id, kind, name, words=()):
    """The id of the new entry."""
    _COLUMNS[kind]  # KeyError for an unknown kind, before it reaches a query
    name, words = clean_label(name), clean_words(words)
    require_user(conn, user_id)
    entry_id = uuid.uuid4()
    query = f"INSERT INTO {kind} (id, user_id, name, also_called) VALUES (%s, %s, %s, %s)"  # noqa: S608  kind checked against _COLUMNS
    _write_name(conn, user_id, kind, name, query, [entry_id, user_id, name, words])
    return entry_id


def seed_categories(conn, user_id, at):
    with as_user(conn, user_id):
        seed_categories_in(conn, user_id, at)


def seed_categories_in(conn, user_id, at):
    """Add the starting categories."""
    for category in tomllib.loads(CATEGORIES.read_text(encoding="utf-8"))["category"]:
        add_in(conn, user_id, "category", category["name"], category["words"])


def rename(conn, user_id, kind, entry_id, name):
    with as_user(conn, user_id):
        rename_in(conn, user_id, kind, entry_id, name)


def rename_in(conn, user_id, kind, entry_id, name):
    _COLUMNS[kind]
    name = clean_label(name)
    require_user(conn, user_id)
    query = f"UPDATE {kind} SET name = %s WHERE user_id = %s AND id = %s"  # noqa: S608  kind checked against _COLUMNS
    _found(_write_name(conn, user_id, kind, name, query, [name, user_id, entry_id]))


def set_words(conn, user_id, kind, entry_id, words):
    with as_user(conn, user_id):
        set_words_in(conn, user_id, kind, entry_id, words)


def set_words_in(conn, user_id, kind, entry_id, words):
    _COLUMNS[kind]
    words = clean_words(words)
    require_user(conn, user_id)
    query = f"UPDATE {kind} SET also_called = %s WHERE user_id = %s AND id = %s"  # noqa: S608  kind checked against _COLUMNS
    _found(conn.execute(query, [words, user_id, entry_id]))


def entries(conn, user_id, kind, archived=False, *, see_private=True):
    with as_user(conn, user_id):
        return entries_in(conn, user_id, kind, archived, see_private=see_private)


def entries_in(conn, user_id, kind, archived=False, *, see_private=True):
    """By name. Archived entries are left out unless asked for, and without `see_private` those used only by private
    items.
    """
    columns = _COLUMNS[kind]
    require_user(conn, user_id)
    where = "user_id = %s"
    if kind in _ARCHIVABLE and not archived:
        where += " AND archived_at IS NULL"
    if not see_private:
        where += f" AND {_visible(kind)}"
    query = f"SELECT {', '.join(columns)} FROM {kind} AS e WHERE {where} ORDER BY lower(name), id"  # noqa: S608  kind and columns checked against _COLUMNS
    return [Entry(**dict(zip(columns, row, strict=True))) for row in conn.execute(query, [user_id])]


def require_visible_entry_in(
    conn: psycopg.Connection, user_id: uuid.UUID, kind: str, entry_id: uuid.UUID, *, see_private: bool = False
) -> None:
    """`NotFound` when there is no such entry, or, without `see_private`, only private items use it."""
    _COLUMNS[kind]
    require_user(conn, user_id)
    where = "user_id = %s AND id = %s"
    if not see_private:
        where += f" AND {_visible(kind)}"
    query = f"SELECT 1 FROM {kind} AS e WHERE {where}"  # noqa: S608  kind checked against _COLUMNS
    if not conn.execute(query, [user_id, entry_id]).fetchone():
        raise NotFound


def match(conn, user_id, kind, word, archived=False, *, see_private=True):
    with as_user(conn, user_id):
        return match_in(conn, user_id, kind, word, archived, see_private=see_private)


def match_in(conn, user_id, kind, word, archived=False, *, see_private=True):
    """The ids whose name or word is `word`. Link one only when there is exactly one."""
    wanted = normalise(clean_name(word))
    return [
        entry.id
        for entry in entries_in(conn, user_id, kind, archived, see_private=see_private)
        if wanted in map(normalise, [entry.name, *entry.also_called])
    ]


def take_turns_adding(conn: psycopg.Connection, user_id: uuid.UUID) -> None:
    """Two requests that may each add the same entry or item take turns: the second finds what the first added.
    Taken before any item lock.
    """
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"capture-add:{user_id}"])


def named_in(
    conn: psycopg.Connection, user_id: uuid.UUID, kind: str, name: str, *, see_private: bool = True
) -> list[uuid.UUID]:
    """The ids that `name` means, archived ones too. A person also answers to their other words; the words of a
    category or a project only help to file a message, so for those the name alone counts.
    """
    if kind == "person":
        return match_in(conn, user_id, kind, name, archived=True, see_private=see_private)
    wanted = normalise(clean_name(name))
    listed = entries_in(conn, user_id, kind, archived=True, see_private=see_private)
    same = [each for each in listed if normalise(each.name) == wanted]
    # Two names that differ in an accent are both allowed: the one typed exactly wins.
    exact = [each for each in same if each.name.casefold() == clean_label(name).casefold()]
    return [each.id for each in (exact or same)[:1]]


def take_in(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    kind: str,
    name: str,
    choice: str | uuid.UUID | None = None,
    *,
    see_private: bool = True,
    words: list[str] | tuple[str, ...] = (),
) -> uuid.UUID:
    """The entry of that name, restored if archived, adding one, with `words`, only when there is none. A name of
    several people raises `SeveralPeople` unless `choice` says which. Without `see_private`, a name that only hidden
    entries have is refused as taken.
    """
    take_turns_adding(conn, user_id)
    found = named_in(conn, user_id, kind, name, see_private=see_private)
    if not found and not see_private and named_in(conn, user_id, kind, name):
        raise ValueError(f"there is already a {kind} with that name")
    if len(found) > 1:
        chosen = [each for each in found if str(each) == str(choice)]
        if not chosen:
            raise SeveralPeople(found)
        found = chosen
    if not found:
        return add_in(conn, user_id, kind, name, words)
    [entry_id] = found
    if kind in _ARCHIVABLE:
        restore_in(conn, user_id, kind, entry_id)
    return entry_id


def remove_category(conn, user_id, category_id, at=None):
    with as_user(conn, user_id):
        remove_category_in(conn, user_id, category_id, at)


def remove_category_in(conn, user_id, category_id, at=None):
    """Its items stay, uncategorised. Without `at` their version does not move and their messages are not marked."""
    require_user(conn, user_id)
    if at is not None:
        require_aware(at)
        # The category first: an item being filed under it is waited for, and then found.
        conn.execute("SELECT 1 FROM category WHERE user_id = %s AND id = %s FOR UPDATE", [user_id, category_id])
        # Locked in id order first, so two changes to the same items cannot deadlock.
        query = "SELECT id FROM item WHERE user_id = %s AND category_id = %s ORDER BY id FOR NO KEY UPDATE"
        item_ids = [row[0] for row in conn.execute(query, [user_id, category_id])]
        query = "UPDATE item SET updated_at = %s WHERE user_id = %s AND category_id = %s"
        conn.execute(query, [at, user_id, category_id])
    _found(conn.execute("DELETE FROM category WHERE user_id = %s AND id = %s", [user_id, category_id]))
    if at is not None:
        # Last, as `outbox` rows are locked last.
        outbox_store.mark_stale(conn, user_id, item_ids, at)


def archive(conn, user_id, kind, entry_id, at):
    with as_user(conn, user_id):
        archive_in(conn, user_id, kind, entry_id, at)


def archive_in(conn, user_id, kind, entry_id, at):
    """A second time keeps the first date."""
    _check_archivable(kind)
    require_aware(at)
    require_user(conn, user_id)
    query = f"UPDATE {kind} SET archived_at = coalesce(archived_at, %s) WHERE user_id = %s AND id = %s"  # noqa: S608  kind checked against _ARCHIVABLE
    _found(conn.execute(query, [at, user_id, entry_id]))


def restore(conn, user_id, kind, entry_id):
    with as_user(conn, user_id):
        restore_in(conn, user_id, kind, entry_id)


def restore_in(conn, user_id, kind, entry_id):
    _check_archivable(kind)
    require_user(conn, user_id)
    query = f"UPDATE {kind} SET archived_at = NULL WHERE user_id = %s AND id = %s"  # noqa: S608  kind checked against _ARCHIVABLE
    _found(conn.execute(query, [user_id, entry_id]))


def edit_person(conn, user_id, person_id, **details):
    with as_user(conn, user_id):
        edit_person_in(conn, user_id, person_id, **details)


def edit_person_in(conn, user_id, person_id, **details):
    """Change `phone`, `telegram_username` or `note`; blank or None clears one."""
    if not details or set(details) - set(_DETAILS):
        raise ValueError("only phone, telegram_username and note can be edited")
    values = [clean_optional(value) for value in details.values()]
    require_user(conn, user_id)
    changes = ", ".join(f"{column} = %s" for column in details)
    query = f"UPDATE person SET {changes} WHERE user_id = %s AND id = %s"  # noqa: S608  column names checked against _DETAILS
    _found(conn.execute(query, [*values, user_id, person_id]))


def _visible(kind):
    """The condition on an entry `e` for a read without private items: nothing uses it, or a public item does."""
    uses = _USES[kind]
    return f"(NOT EXISTS (SELECT FROM {uses}) OR EXISTS (SELECT FROM {uses} AND NOT u.is_private))"  # noqa: S608  SQL fragments written in this module


def _check_archivable(kind):
    if kind not in _ARCHIVABLE:
        raise ValueError("only projects and people are archived")


def _found(cursor):
    if not cursor.rowcount:
        raise NotFound


def _write_name(conn, user_id, kind, name, query, params):
    """Run a query that stores a name, in a savepoint, so that a refusal leaves the transaction usable."""
    try:
        with conn.transaction():
            return conn.execute(query, params)
    except psycopg.errors.UniqueViolation:
        if kind == "project":
            held = conn.execute(
                "SELECT id FROM project WHERE user_id = %s AND lower(name) = lower(%s) AND archived_at IS NOT NULL",
                [user_id, name],
            ).fetchone()
            if held:
                raise ArchivedName(held[0]) from None
        raise ValueError(f"there is already a {kind} with that name") from None
