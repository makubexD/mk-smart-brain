"""No order of the actions leaves an open item that can no longer remind (spec-follow-up.md sections 3, 5 and 6).

Two items of one user, on the real operations. `X` is under test; `A` is the item it can wait for. After every action
the rule is checked from the stored rows, without asking the code under test whether silence is meant.
"""

import itertools
import os
import random
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import psycopg
import pytest

from brain import actions, availability, follow_up, follow_up_store, items, ledger, lists, occurrences, ticker
from brain.db.session import require_user
from conftest import USER_A
from seed import SEEDS

LIMA = ZoneInfo("America/Lima")
# 2 March 2026 is a Monday.
NOW = datetime(2026, 3, 2, 10, tzinfo=LIMA)
TODAY = NOW.date()
STEP = timedelta(hours=1)
DEPTH = int(os.environ.get("STUCK_DEPTH", "2"))
# How far ahead of the clock or of the item's date the next reminder may be.
FARTHEST = timedelta(days=15)
# A pass may only move the row: the reminder has this many passes to be queued.
PASSES = 3
# More ticks than the question of an ignored item takes.
IGNORED_TICKS = 100

# The random walks: the same seed gives the same walks.
SEED = int(os.environ.get("STUCK_SEED", "1"))
WALKS = int(os.environ.get("STUCK_WALKS", "5"))
WALK_LENGTH = 8
# The one refusal each action may answer; any other fails the test.
# A `date` repeat takes another date only before its next occurrence.
_PAST_NEXT = (ValueError, "another date stays before the next occurrence")
REFUSALS: dict[str, tuple[type[Exception], str]] = {"reschedule_near": _PAST_NEXT, "reschedule_far": _PAST_NEXT}

X_KINDS = ("dated", "undated", "due", "daily", "done_repeat", "held")
A_KINDS = ("once", "salary")
IGNORED_KINDS = ("undated", "daily")
# A start is the kind of `X` and either the kind of `A`, or "ignored": `X` is at the question.
STARTS = (*itertools.product(X_KINDS, A_KINDS), *((x_kind, "ignored") for x_kind in IGNORED_KINDS))


@pytest.fixture(autouse=True)
def no_holidays(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(follow_up_store, "_holidays", dict)


@pytest.fixture(autouse=True)
def nested_ticker(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ticker's pass inside the sequence's transaction, so that it is rolled back with it."""

    @contextmanager
    def as_user(conn: psycopg.Connection, user_id: uuid.UUID) -> Iterator[psycopg.Connection]:
        with conn.transaction():
            require_user(conn, user_id)
            yield conn

    monkeypatch.setattr(ticker, "as_user", as_user)


@dataclass(frozen=True)
class World:
    """One superuser connection: operations and passes take their role, everything else reads past row security."""

    conn: psycopg.Connection
    x: uuid.UUID
    a: uuid.UUID
    keys: Iterator[int] = field(default_factory=itertools.count)

    def key(self) -> str:
        return f"request-{next(self.keys)}"

    def as_role(self, role: str, call: Callable[[], object]) -> object:
        """`call` in a savepoint of its own; a refusal rolls it back, the role included."""
        with self.conn.transaction():
            self.conn.execute(f"SET LOCAL ROLE {role}")
            result = call()
            self.conn.execute("RESET ROLE")
        return result

    def value(self, query: str, *params: object) -> object:
        row = self.conn.execute(query, params).fetchone()
        return row and row[0]

    def state(self, item_id: uuid.UUID) -> str:
        return self.value("SELECT state FROM item WHERE id = %s", item_id)

    def follow_up(self, item_id: uuid.UUID, column: str) -> object:
        return self.value(f"SELECT {column} FROM follow_up WHERE item_id = %s", item_id)

    def earliest_fire(self) -> datetime | None:
        return self.value("SELECT min(next_fire_at) FROM follow_up")

    def completion(self, item_id: uuid.UUID) -> uuid.UUID | None:
        """The latest one that was not undone."""
        query = "SELECT id FROM completion WHERE item_id = %s AND undone_at IS NULL ORDER BY recorded_at DESC"
        return self.value(query, item_id)

    def queued(self, item_id: uuid.UUID) -> int:
        return self.value("SELECT count(*) FROM outbox WHERE item_id = %s", item_id)

    def at_question(self) -> bool:
        """An `ask` of `X` was delivered and not answered."""
        query = (
            "SELECT 1 FROM outbox AS o JOIN follow_up AS f ON f.item_id = o.item_id WHERE o.item_id = %s"
            " AND o.kind = 'ask' AND o.delivered_at > coalesce(f.last_response_at, '-infinity')"
        )
        return self.value(query, self.x) is not None

    def tick(self, now: datetime) -> None:
        tally = ticker._Tally()
        self.as_role("ticker", lambda: ticker._tick_user(self.conn, USER_A, now, {}, tally))
        assert not tally.failed, "the pass failed"


def build(dsn_conn: psycopg.Connection, x_kind: str, a_kind: str) -> World:
    """The two items, as they are just after they are written."""
    SEEDS["app_user"](dsn_conn, USER_A)
    dsn_conn.execute("SELECT set_config('app.user_id', %s, false)", [str(USER_A)])
    world = World(dsn_conn, uuid.uuid4(), uuid.uuid4())

    def create(title: str, **fields: object) -> uuid.UUID:
        return items.create_in(dsn_conn, USER_A, NOW, title, **fields).item_id

    def write() -> tuple[uuid.UUID, uuid.UUID]:
        availability.seed_week_in(dsn_conn, USER_A, NOW)
        friend = lists.add_in(dsn_conn, USER_A, "person", "friend")
        people = [(friend, "with")]
        dates = {}
        if x_kind == "dated":
            dates = {"on": _day(TODAY + timedelta(days=1))}
        elif x_kind == "due":
            dates = {"due": _day(TODAY + timedelta(days=10))}
        elif x_kind == "held":
            owner = lists.add_in(dsn_conn, USER_A, "person", "owner")
            people.append((owner, "counterparty"))
        x = create("X", dates=dates, people=people)
        if x_kind == "daily":
            follow_up.set_repeat_in(dsn_conn, USER_A, x, NOW, 1, "day", "date")
        elif x_kind == "done_repeat":
            follow_up.set_repeat_in(dsn_conn, USER_A, x, NOW, 2, "day", "done", 3)
        elif x_kind == "held":
            ledger.set_money_in(dsn_conn, USER_A, x, NOW, "held", "PEN")
            ledger.record_in(dsn_conn, USER_A, x, NOW, "principal", Decimal(100), "principal")
        a = create("A", dates={"on": _day(TODAY + timedelta(days=1))})
        if a_kind == "salary":
            follow_up.set_repeat_in(dsn_conn, USER_A, a, NOW, 1, "month", "date")
        return x, a

    x, a = world.as_role("app", write)
    return World(dsn_conn, x, a)


def _day(day: date) -> items.Day:
    return items.Day(day, day)


@dataclass(frozen=True)
class Action:
    name: str
    offered: Callable[[World], bool]
    call: Callable[[World, datetime], object] | None = None  # an operation; None for a pass of the ticker
    delivery: str | None = None  # of a pass: what becomes of the messages, or None to leave them pending
    # shortcut: the state after such a move is not checked; the tests of done, drop and undo cover it.
    moves: str | None = None  # the item, "x" or "a", that the action may close or reopen


def _open_x(world: World) -> bool:
    return world.state(world.x) == "open"


def _open_a(world: World) -> bool:
    return world.state(world.a) == "open"


def _money(world: World) -> str | None:
    return world.value("SELECT direction FROM money WHERE item_id = %s", world.x)


def _done(item: str) -> Callable[[World, datetime], object]:
    def call(world: World, now: datetime) -> object:
        return ledger.done_in(world.conn, USER_A, getattr(world, item), world.key(), now) is not None

    return call


def _drop(item: str) -> Callable[[World, datetime], object]:
    def call(world: World, now: datetime) -> object:
        item_id = getattr(world, item)
        balance = "keep" if item == "x" and _money(world) == "held" else None
        return ledger.drop_in(world.conn, USER_A, item_id, world.key(), now, balance) is not None

    return call


def _undo_drop(item: str) -> Callable[[World, datetime], object]:
    def call(world: World, now: datetime) -> object:
        return ledger.undo_drop_in(world.conn, USER_A, getattr(world, item), now)

    return call


def _undo_done(item: str) -> Callable[[World, datetime], object]:
    def call(world: World, now: datetime) -> object:
        item_id = getattr(world, item)
        completion_id = world.value(
            "SELECT id FROM completion WHERE item_id = %s AND undone_at IS NULL ORDER BY recorded_at DESC", item_id
        )
        return ledger.undo_done_in(world.conn, USER_A, item_id, completion_id, now)

    return call


def _snooze(choice: str) -> Callable[[World, datetime], object]:
    def call(world: World, now: datetime) -> object:
        revision = follow_up.revision_in(world.conn, USER_A, world.x)
        return follow_up.snooze_in(world.conn, USER_A, world.x, now, choice, revision) is not None

    return call


def _undo_snooze(world: World, now: datetime) -> object:
    revision = follow_up.revision_in(world.conn, USER_A, world.x)
    return actions.undo_snooze_in(world.conn, USER_A, world.x, now, revision)


def _changes(world: World, column: str, call: Callable[[], None]) -> bool:
    """Whether `call` changed this column of `X`, for an operation that returns nothing."""
    query = f"SELECT {column} FROM follow_up WHERE item_id = %s"
    before = world.conn.execute(query, [world.x]).fetchone()
    call()
    return world.conn.execute(query, [world.x]).fetchone() != before


def _wait(world: World, now: datetime) -> bool:
    return _changes(world, "waits_since", lambda: follow_up.set_wait_in(world.conn, USER_A, world.x, now, world.a))


def _unwait(world: World, now: datetime) -> bool:
    return _changes(world, "waits_since", lambda: follow_up.set_wait_in(world.conn, USER_A, world.x, now, None))


def _turn(world: World, now: datetime) -> bool:
    days = None if world.follow_up(world.x, "turn_days") else 7
    return _changes(world, "turn_days", lambda: follow_up.set_turn_in(world.conn, USER_A, world.x, now, days))


def _swap(world: World, now: datetime) -> object:
    anchor = world.value("SELECT turn_anchor FROM follow_up WHERE item_id = %s", world.x)
    return follow_up.swap_turn_in(world.conn, USER_A, world.x, now, anchor)


# shortcut: what «Mantener» and another date change is not checked, as either may rightly change nothing.
def _keep(world: World, now: datetime) -> None:
    follow_up.keep_in(world.conn, USER_A, world.x, now)


ACTIONS = (
    Action("done_x", lambda w: _open_x(w) and _money(w) != "held", _done("x"), moves="x"),
    Action("done_a", _open_a, _done("a"), moves="a"),
    Action("hour_x", _open_x, _snooze("hour")),
    Action("drop_x", _open_x, _drop("x"), moves="x"),
    Action("drop_a", _open_a, _drop("a"), moves="a"),
    Action("undo_drop_x", lambda w: w.state(w.x) == "dropped", _undo_drop("x"), moves="x"),
    Action("undo_drop_a", lambda w: w.state(w.a) == "dropped", _undo_drop("a"), moves="a"),
    Action("snooze_x", _open_x, _snooze("tomorrow")),
    Action(
        "wait_x",
        lambda w: _open_x(w) and _open_a(w) and (not w.follow_up(w.x, "waits_for_item_id") or _wait_ended(w)),
        _wait,
    ),
    Action("unwait_x", lambda w: w.follow_up(w.x, "waits_for_item_id") is not None, _unwait),
    Action("turn_x", _open_x, _turn),
    Action("swap_x", lambda w: _open_x(w) and w.follow_up(w.x, "turn_days") is not None, _swap),
    Action("undo_done_x", lambda w: w.completion(w.x) is not None, _undo_done("x"), moves="x"),
    Action("undo_done_a", lambda w: w.completion(w.a) is not None, _undo_done("a"), moves="a"),
    # A snooze ends by itself, and only one that still stands has a button to undo it.
    Action("undo_snooze_x", lambda w: _open_x(w) and w.follow_up(w.x, "paused_until") is not None, _undo_snooze),
    Action("keep_x", lambda w: _open_x(w) and w.at_question(), _keep),
    Action("lost_tick", lambda w: w.earliest_fire() is not None, delivery="failed"),
    Action("tick", lambda w: w.earliest_fire() is not None, delivery="sent"),
)


def _repeats(world: World) -> bool:
    return world.follow_up(world.x, "repeat_every") is not None


def _skip_once(world: World, now: datetime) -> object:
    day = occurrences.occurrence_of(world.conn, USER_A, world.x).day
    return follow_up.skip_once_in(world.conn, USER_A, world.x, now, day)


def _reschedule(ahead: int) -> Callable[[World, datetime], None]:
    def call(world: World, now: datetime) -> None:
        follow_up.reschedule_in(world.conn, USER_A, world.x, now, now.date() + timedelta(days=ahead))

    return call


def _on_ignore(value: str) -> Action:
    def call(world: World, now: datetime) -> bool:
        def change() -> None:
            follow_up.set_on_ignore_in(world.conn, USER_A, world.x, now, value)

        return _changes(world, "on_ignore", change)

    return Action(f"{value}_x", lambda w: _open_x(w) and w.follow_up(w.x, "on_ignore") != value, call)


# Only the walks use these.
WALK_ACTIONS = (
    *ACTIONS,
    Action("skip_x", lambda w: _open_x(w) and _repeats(w), _skip_once),
    Action("reschedule_near", _open_x, _reschedule(1)),
    Action("reschedule_far", _open_x, _reschedule(5)),
    _on_ignore("never"),
    _on_ignore("escalate"),
    # Messages that wait, so that the next actions meet them; a later `tick` delivers them.
    Action("queue_tick", lambda w: w.earliest_fire() is not None),
)


def apply(world: World, action: Action, clock: datetime) -> datetime:
    """Do `action` an hour later, and return the clock after it."""
    now = clock + STEP
    if action.call:
        changed = world.as_role("app", lambda: action.call(world, now))
        assert changed is not False, "the action changed nothing"
        return now
    now = max(now, world.earliest_fire())
    world.tick(now)
    if action.delivery:
        world.conn.execute(
            "UPDATE outbox SET status = %(status)s, delivered_at ="
            " CASE WHEN %(status)s = 'sent' THEN %(now)s::timestamptz END WHERE status = 'pending'",
            {"status": action.delivery, "now": now},
        )
    return now


def check(world: World, clock: datetime) -> None:
    """Raise `AssertionError` unless every open item can still remind."""
    for name, item_id in (("X", world.x), ("A", world.a)):
        if world.state(item_id) != "open":
            continue
        next_at = world.follow_up(item_id, "next_fire_at")
        if next_at is None:
            assert _never_reminds(world, item_id) or _waits_for_open(world, item_id), f"{name}: no next reminder"
            continue
        assert next_at <= _limit(world, item_id, clock), f"{name}: the next reminder is too far, {next_at}"
        query = (
            "SELECT 1 FROM follow_up_attempt AS a JOIN follow_up AS f ON f.id = a.follow_up_id"
            " WHERE f.item_id = %s AND a.scheduled_for = %s"
        )
        assert not world.value(query, item_id, next_at), f"{name}: the next reminder was already attempted, {next_at}"
        with world.conn.transaction(force_rollback=True):
            assert _is_queued(world, item_id, max(clock, next_at)), f"{name}: the reminder is never queued, {next_at}"


def _limit(world: World, item_id: uuid.UUID, clock: datetime) -> datetime:
    latest = world.value(
        "SELECT max(coalesce(last_day, (at AT TIME ZONE 'America/Lima')::date)) FROM item_date WHERE item_id = %s",
        item_id,
    )
    base = max(clock, datetime.combine(latest, time.max, LIMA)) if latest else clock
    return base + FARTHEST


def _never_reminds(world: World, item_id: uuid.UUID) -> bool:
    query = (
        "SELECT 1 FROM money AS m WHERE m.item_id = %s AND m.direction IN ('held', 'advance')"
        " AND NOT EXISTS (SELECT FROM item_date AS d WHERE d.item_id = m.item_id)"
    )
    return world.value(query, item_id) is not None


def _wait_ended(world: World) -> bool:
    """A stored wait whose awaited item was done since it began, and since `X` was."""
    query = (
        "SELECT 1 FROM follow_up AS f JOIN completion AS c ON c.item_id = f.waits_for_item_id"
        " WHERE f.item_id = %s AND c.undone_at IS NULL AND c.recorded_at > greatest(f.waits_since,"
        " (SELECT max(o.recorded_at) FROM completion AS o WHERE o.item_id = f.item_id AND o.undone_at IS NULL))"
    )
    return world.value(query, world.x) is not None


def _waits_for_open(world: World, item_id: uuid.UUID) -> bool:
    query = (
        "SELECT 1 FROM follow_up AS f JOIN item AS w ON w.id = f.waits_for_item_id AND w.state = 'open'"
        " WHERE f.item_id = %(item)s"
        " AND NOT EXISTS (SELECT FROM item_date AS d WHERE d.item_id = f.item_id AND d.role = 'due')"
        " AND NOT EXISTS (SELECT FROM completion AS c WHERE c.item_id = w.id AND c.undone_at IS NULL"
        " AND c.recorded_at > greatest(f.waits_since, (SELECT max(o.recorded_at) FROM completion AS o"
        " WHERE o.item_id = f.item_id AND o.undone_at IS NULL)))"
    )
    return world.conn.execute(query, {"item": item_id}).fetchone() is not None


def _is_queued(world: World, item_id: uuid.UUID, now: datetime) -> bool:
    before = world.queued(item_id)
    for _ in range(PASSES):
        world.tick(now)
        if world.queued(item_id) > before:
            return True
        following = world.follow_up(item_id, "next_fire_at")
        if following is None or not now < following <= _limit(world, item_id, now):
            return False
        now = following
    return False


def step(world: World, action: Action, clock: datetime, trail: tuple[str, ...], start: str) -> datetime:
    """`action` and the check after it. An expected refusal changes nothing and the sequence goes on."""
    try:
        before = {"x": world.state(world.x), "a": world.state(world.a)}
        try:
            clock = apply(world, action, clock)
        except Exception as err:
            if (type(err), str(err)) != REFUSALS.get(action.name):
                raise
        for name, item_id in (("x", world.x), ("a", world.a)):
            assert name == action.moves or world.state(item_id) == before[name], (
                f"{name.upper()} was closed or reopened"
            )
        check(world, clock)
    except Exception as err:
        raise AssertionError(f"start {start}, after {', '.join((*trail, action.name))}: {err}") from err
    return clock


def every_order(world: World, clock: datetime, start: str, trail: tuple[str, ...] = ()) -> None:
    for action in ACTIONS:
        if not action.offered(world):
            continue
        with world.conn.transaction(force_rollback=True):
            later = step(world, action, clock, trail, start)
            if len(trail) + 1 < DEPTH:
                every_order(world, later, start, (*trail, action.name))


def open_start(conn: psycopg.Connection, x_kind: str, a_kind: str) -> tuple[World, datetime]:
    """The start and its clock. An ignored one is ticked and delivered until `X` is asked about."""
    if a_kind != "ignored":
        return build(conn, x_kind, a_kind), NOW
    tick = next(action for action in ACTIONS if action.name == "tick")
    world, clock = build(conn, x_kind, "once"), NOW
    for _ in range(IGNORED_TICKS):
        clock = step(world, tick, clock, (), f"ignored {x_kind}")
        if world.at_question():
            break
    assert world.at_question()
    return world, clock


def walk(world: World, clock: datetime, start: str, choose: random.Random) -> tuple[str, ...]:
    """Up to `WALK_LENGTH` offered actions taken at random, then undone. Their names."""
    trail: tuple[str, ...] = ()
    with world.conn.transaction(force_rollback=True):
        for _ in range(WALK_LENGTH):
            offered = [action for action in WALK_ACTIONS if action.offered(world)]
            if not offered:
                break
            action = choose.choice(offered)
            clock = step(world, action, clock, trail, start)
            trail = (*trail, action.name)
    return trail


@pytest.fixture
def admin(fresh_database: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(fresh_database, autocommit=True) as conn:
        yield conn


def force_next(world: World, item_id: uuid.UUID, at: datetime | None) -> None:
    world.conn.execute("UPDATE follow_up SET next_fire_at = %s WHERE item_id = %s", [at, item_id])


def run(world: World, *names: str, clock: datetime = NOW) -> datetime:
    by_name = {action.name: action for action in ACTIONS}
    for position, name in enumerate(names):
        assert by_name[name].offered(world), name
        clock = step(world, by_name[name], clock, names[:position], "given")
    return clock


def test_the_check_refuses_an_item_left_with_no_reminder(admin: psycopg.Connection) -> None:
    with admin.transaction():
        world = build(admin, "dated", "once")
        force_next(world, world.x, None)

        with pytest.raises(AssertionError, match="X: no next reminder"):
            check(world, NOW)


def test_the_check_refuses_a_reminder_already_attempted(admin: psycopg.Connection) -> None:
    with admin.transaction():
        world = build(admin, "dated", "once")
        clock = run(world, "tick")
        attempted = world.value(
            "SELECT a.scheduled_for FROM follow_up_attempt AS a JOIN follow_up AS f ON f.id = a.follow_up_id"
            " WHERE f.item_id = %s",
            world.x,
        )
        assert attempted
        force_next(world, world.x, attempted)

        with pytest.raises(AssertionError, match="already attempted"):
            check(world, clock)


@pytest.mark.parametrize(
    ("x_kind", "ahead", "rule"),
    [("held", timedelta(hours=2), "never queued"), ("undated", timedelta(days=60), "too far")],
    ids=["never queued", "too far"],
)
def test_the_check_refuses_a_reminder_that_will_not_come(
    admin: psycopg.Connection, x_kind: str, ahead: timedelta, rule: str
) -> None:
    with admin.transaction():
        world = build(admin, x_kind, "once")
        force_next(world, world.x, NOW + ahead)

        with pytest.raises(AssertionError, match=rule):
            check(world, NOW)


def test_the_check_refuses_an_item_closed_by_another_action(admin: psycopg.Connection) -> None:
    with admin.transaction():
        world = build(admin, "dated", "once")
        close = Action("close", _open_x, _done("x"))

        with pytest.raises(AssertionError, match="X was closed or reopened"):
            step(world, close, NOW, (), "given")


@pytest.mark.parametrize(("x_kind", "names"), [("held", ()), ("undated", ("wait_x",))], ids=["held", "waiting"])
def test_the_check_accepts_a_silence_that_is_meant(
    admin: psycopg.Connection, x_kind: str, names: tuple[str, ...]
) -> None:
    with admin.transaction():
        world = build(admin, x_kind, "once")
        clock = run(world, *names)

        assert world.follow_up(world.x, "next_fire_at") is None
        check(world, clock)


def test_the_check_refuses_a_silent_repeat_that_waits_for_a_done_item(admin: psycopg.Connection) -> None:
    with admin.transaction():
        world = build(admin, "daily", "once")
        clock = run(world, "wait_x", "done_a", "done_x")
        force_next(world, world.x, None)

        with pytest.raises(AssertionError, match="X: no next reminder"):
            check(world, clock)


@pytest.mark.parametrize("a_kind", A_KINDS)
@pytest.mark.parametrize("x_kind", X_KINDS)
def test_every_order_from_a_fresh_start(admin: psycopg.Connection, x_kind: str, a_kind: str) -> None:
    with admin.transaction():
        world = build(admin, x_kind, a_kind)
        check(world, NOW)
        every_order(world, NOW, f"{x_kind}/{a_kind}")


@pytest.mark.parametrize("x_kind", IGNORED_KINDS)
def test_every_order_from_an_ignored_item(admin: psycopg.Connection, x_kind: str) -> None:
    with admin.transaction():
        world, clock = open_start(admin, x_kind, "ignored")
        check(world, clock)
        every_order(world, clock, f"ignored {x_kind}")


@pytest.mark.parametrize(("x_kind", "a_kind"), STARTS)
def test_random_walks(admin: psycopg.Connection, x_kind: str, a_kind: str) -> None:
    with admin.transaction():
        world, clock = open_start(admin, x_kind, a_kind)
        for number in range(WALKS):
            seed = f"{SEED}/{x_kind}/{a_kind}/{number}"
            walk(world, clock, f"{x_kind}/{a_kind} seed {seed}", random.Random(seed))


def test_the_same_seed_gives_the_same_walk(admin: psycopg.Connection) -> None:
    with admin.transaction():
        world, clock = open_start(admin, "daily", "once")

        first = walk(world, clock, "daily/once", random.Random(SEED))

        assert walk(world, clock, "daily/once", random.Random(SEED)) == first
        assert len(first) == WALK_LENGTH
