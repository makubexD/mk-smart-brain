"""When the user can be reminded, as stored (spec-availability.md). The rules are in `schedule`.

Every operation is a pair: `name` opens the user's transaction and `name_in` works inside one.
"""

import uuid
from contextlib import contextmanager

from brain import schedule, settings
from brain.clock import require_aware
from brain.db.session import as_user, require_user

KINDS = ("sleep", "work", "lunch")
_MINUTES_A_DAY = 24 * 60

settings.registry.declare(settings.Setting("lunch_is_personal", "bool", False, "availability"))
settings.registry.declare(settings.Setting("urgent_at_lunch", "bool", True, "availability"))


@contextmanager
def changing_schedule(conn, user_id, at):
    """Every write to the week, a day off or a trip goes through here, in a savepoint of its own.

    Two changes of one user take turns: the lock is held until the transaction ends.
    """
    require_aware(at)
    require_user(conn, user_id)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"schedule:{user_id}"])
        yield


def set_blocks(conn, user_id, at, kind, blocks):
    """Replace every block of one kind. An empty list removes the kind."""
    with as_user(conn, user_id):
        set_blocks_in(conn, user_id, at, kind, blocks)


def set_blocks_in(conn, user_id, at, kind, blocks):
    with changing_schedule(conn, user_id, at):
        _check_blocks(kind, blocks)
        conn.execute("DELETE FROM week_block WHERE user_id = %s AND kind = %s", [user_id, kind])
        for block in blocks:
            conn.execute(
                "INSERT INTO week_block (id, user_id, kind, weekdays, starts, ends) VALUES (%s, %s, %s, %s, %s, %s)",
                [uuid.uuid4(), user_id, kind, sorted(block.weekdays), block.starts, block.ends],
            )


def seed_week_in(conn, user_id, at):
    """The week a new user starts with."""
    for kind in KINDS:
        set_blocks_in(conn, user_id, at, kind, [block for block in schedule.PRESET if block.kind == kind])


def _check_blocks(kind, blocks):
    if kind not in KINDS:
        raise ValueError("unknown kind of block")
    taken = set()
    for block in blocks:
        if block.kind != kind:
            raise ValueError("a block of another kind")
        if not block.weekdays:
            raise ValueError("a block with no weekday")
        for weekday in block.weekdays:
            if type(weekday) is not int or not 1 <= weekday <= 7:
                raise ValueError("a weekday is a number from 1 to 7")
            if weekday in taken:
                raise ValueError("two blocks on one weekday")
            taken.add(weekday)
        if any(at.second or at.microsecond or at.tzinfo for at in (block.starts, block.ends)):
            raise ValueError("a time is in hours and minutes, with no zone")
        if block.starts == block.ends:
            raise ValueError("a block starts and ends at the same time")
    if kind == "sleep":
        _check_awake(blocks)


def _check_awake(blocks):
    """Some minute of every day is left awake, also after the tail of the night before."""
    by_weekday = {weekday: block for block in blocks for weekday in block.weekdays}
    for weekday in range(1, 8):
        asleep = set()
        today, before = by_weekday.get(weekday), by_weekday.get((weekday - 2) % 7 + 1)
        if today:
            starts, ends = _minute(today.starts), _minute(today.ends)
            asleep.update(range(starts, ends if starts < ends else _MINUTES_A_DAY))
        if before and before.starts > before.ends:
            asleep.update(range(_minute(before.ends)))
        if len(asleep) == _MINUTES_A_DAY:
            raise ValueError("no minute of a day would be left awake")


def _minute(at):
    return at.hour * 60 + at.minute
