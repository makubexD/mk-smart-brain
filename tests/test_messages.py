"""The message structure built from stored rows (spec-delivery.md section 3)."""

import uuid
from datetime import date, datetime, time, timedelta
from itertools import count
from zoneinfo import ZoneInfo

import psycopg
import pytest
from psycopg.rows import namedtuple_row

from brain import availability, follow_up, follow_up_store, items, ledger, messages, settings, states
from brain.db.session import as_user
from conftest import connect
from seed import SEEDS

LIMA = ZoneInfo("America/Lima")
# Monday 2 March 2026.
MON, FRIDAY = date(2026, 3, 2), date(2026, 3, 6)


def at(hour: int, minute: int = 0, day: date = MON) -> datetime:
    return datetime.combine(day, time(hour, minute), LIMA)


NOW, DUE, CHANGE, LATER = at(10), at(11), at(12), at(13)


@pytest.fixture(autouse=True)
def no_holidays(monkeypatch):
    monkeypatch.setattr(follow_up_store, "_holidays", dict)


@pytest.fixture
def admin(database):
    with psycopg.connect(database, autocommit=True) as conn:
        yield conn


@pytest.fixture
def conn(database):
    with connect(database, "app") as conn:
        yield conn


@pytest.fixture
def user(admin, conn):
    user_id = uuid.uuid4()
    SEEDS["app_user"](admin, user_id)
    with as_user(conn, user_id):
        availability.seed_week_in(conn, user_id, NOW)
    return user_id


class Queue:
    """Outbox rows as `ticker` and a send would leave them."""

    def __init__(self, admin, conn, user_id):
        self.admin, self.conn, self.user_id = admin, conn, user_id
        self._numbers = count()

    def row(self, item_id, kind="reminder", scheduled_for=DUE, skipped=0):
        """A pending row, with an attempt that fired at its instant."""
        attempt, row = uuid.uuid4(), uuid.uuid4()
        follow_up_id = self.admin.execute("SELECT id FROM follow_up WHERE item_id = %s", [item_id]).fetchone()[0]
        # One attempt for each instant of a follow-up.
        fired_at = scheduled_for + timedelta(microseconds=next(self._numbers))
        self.admin.execute(
            "INSERT INTO follow_up_attempt (id, user_id, follow_up_id, scheduled_for, kind, fired_at)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            [attempt, self.user_id, follow_up_id, fired_at, kind, scheduled_for],
        )
        self.admin.execute(
            "INSERT INTO outbox (id, user_id, attempt_id, item_id, kind, scheduled_for, skipped)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [row, self.user_id, attempt, item_id, kind, scheduled_for, skipped],
        )
        return row

    def rows(self, ids):
        with self.admin.cursor(row_factory=namedtuple_row) as cursor:
            return cursor.execute("SELECT * FROM outbox WHERE id = ANY(%s) ORDER BY scheduled_for", [ids]).fetchall()

    def send(self, *rows, delivered_at=DUE):
        """One message with these rows: the last of each item `sent`, the others `merged`."""
        message_id = uuid.uuid4()
        self.admin.execute(
            "INSERT INTO sent_message (id, user_id, channel, provider_message_id, sent_at)"
            " VALUES (%s, %s, 'telegram', %s, %s)",
            [message_id, self.user_id, str(next(self._numbers)), delivered_at],
        )
        winners = {row.item_id: row.id for row in self.rows(list(rows))}
        for row in rows:
            status = "sent" if row in winners.values() else "merged"
            self.admin.execute(
                "UPDATE outbox SET status = %s, delivered_at = %s, message_id = %s WHERE id = %s",
                [status, delivered_at, message_id, row],
            )
        return message_id

    def line(self, *rows, now=DUE):
        with as_user(self.conn, self.user_id):
            return messages.new_line(self.conn, self.user_id, self.rows(list(rows)), now)

    def rebuilt(self, message_id, now=LATER):
        with as_user(self.conn, self.user_id):
            return messages.of_sent(self.conn, self.user_id, message_id, now)


@pytest.fixture
def queue(admin, conn, user):
    return Queue(admin, conn, user)


def create(conn, user, title="Foco", on=FRIDAY, **fields):
    return items.create(conn, user, NOW, title, dates={"on": items.Day(on, on)}, **fields).item_id


def repeating(conn, user):
    item_id = create(conn, user)
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "week")
    return item_id


def test_a_line_on_time_is_not_late_also_when_rebuilt_later(conn, user, queue):
    item_id = create(conn, user)
    row = queue.row(item_id)

    line = queue.line(row, now=at(11, 15))
    assert (line.item_id, line.outbox_id, line.kind) == (item_id, row, "reminder")
    assert (line.title, line.state) == ("Foco", "live")
    assert (line.late_since, line.count, line.owed, line.links) == (None, 1, (), ())

    (rebuilt,) = queue.rebuilt(queue.send(row), now=at(12, 30)).lines
    assert rebuilt == line


def test_a_late_line_has_the_oldest_time_and_counts_rows_and_skipped(conn, user, queue):
    item_id = create(conn, user)
    old, new = queue.row(item_id, scheduled_for=at(10, 44), skipped=1), queue.row(item_id)

    line = queue.line(old, new, now=DUE)

    assert (line.outbox_id, line.late_since, line.count) == (new, at(10, 44), 3)
    (rebuilt,) = queue.rebuilt(queue.send(old, new)).lines
    assert rebuilt == line


def test_the_late_limit_is_a_setting(conn, user, queue):
    row = queue.row(create(conn, user))
    settings.registry.set_value(conn, user, "late_after_minutes", 60, NOW)

    assert queue.line(row, now=at(12)).late_since is None
    assert queue.line(row, now=at(12, 1)).late_since == DUE


@pytest.mark.parametrize(
    "kinds, winner",
    [(["reminder", "ask"], "ask"), (["turn", "reminder"], "reminder"), (["turn"], "turn")],
)
def test_ask_wins_over_reminder_which_wins_over_turn(conn, user, queue, kinds, winner):
    item_id = create(conn, user)
    rows = [queue.row(item_id, kind, at(10, minute)) for minute, kind in zip((55, 50), kinds, strict=False)]

    line = queue.line(*rows)

    assert line.kind == winner
    assert line.outbox_id == rows[kinds.index(winner)]


def test_a_repeating_bill_lists_its_unpaid_dates(conn, user, queue):
    item_id = create(conn, user)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "month")

    line = queue.line(queue.row(item_id), now=at(11, day=date(2026, 5, 10)))

    assert line.owed == (FRIDAY, date(2026, 4, 6), date(2026, 5, 6))


def test_the_title_is_the_current_one_and_cut(conn, user, queue):
    item_id = create(conn, user)
    row = queue.row(item_id)
    settings.registry.set_value(conn, user, "line_max_chars", 20, NOW)

    items.edit(conn, user, item_id, NOW, title="a" * 20)
    assert queue.line(row).title == "a" * 20

    items.edit(conn, user, item_id, NOW, title="b" * 21)
    assert queue.line(row).title == "b" * 19 + "…"


@pytest.mark.parametrize("private", [False, True])
def test_links_come_for_each_linked_person(conn, admin, user, queue, private):
    person = uuid.uuid4()
    admin.execute("INSERT INTO person (id, user_id, name, phone) VALUES (%s, %s, 'Ana', '987654321')", [person, user])
    item_id = create(conn, user, people=[(person, "counterparty")], is_private=private)

    (link,) = queue.line(queue.row(item_id)).links

    assert link.url.startswith("https://wa.me/51987654321?text=")
    assert link.url.endswith("text=") is private


def done(c, a, u, i):
    completion = states.done(c, u, i, "k", CHANGE).completion_id
    return lambda: states.undo_done(c, u, i, completion, CHANGE)


def dropped(c, a, u, i):
    states.drop(c, u, i, CHANGE)
    return lambda: states.undo_drop(c, u, i, CHANGE)


def snoozed(c, a, u, i):
    revision = a.execute("SELECT snooze_revision FROM follow_up WHERE item_id = %s", [i]).fetchone()[0]
    pause = follow_up.snooze(c, u, i, CHANGE, "tomorrow", revision)
    return lambda: follow_up.undo_snooze(c, u, i, CHANGE, pause)


def skipped(c, a, u, i):
    follow_up.skip_once(c, u, i, CHANGE, FRIDAY)


@pytest.mark.parametrize(
    "make, change, state",
    [
        (create, done, "done"),
        (repeating, done, "done"),
        (create, dropped, "dropped"),
        (create, snoozed, "snoozed"),
        (repeating, skipped, "skipped"),
    ],
    ids=["done", "done on a repeating item", "dropped", "snoozed", "skipped"],
)
def test_a_sent_line_shows_what_happened_since(conn, admin, user, queue, make, change, state):
    item_id = make(conn, user)
    message_id = queue.send(queue.row(item_id))
    assert [line.state for line in queue.rebuilt(message_id).lines] == ["live"]

    undo = change(conn, admin, user, item_id)

    assert [line.state for line in queue.rebuilt(message_id).lines] == [state]
    if undo:
        undo()
        assert [line.state for line in queue.rebuilt(message_id).lines] == ["live"]


def test_a_done_between_the_attempt_and_the_send_counts(conn, user, queue):
    item_id = repeating(conn, user)
    row = queue.row(item_id)
    states.done(conn, user, item_id, "k", CHANGE)

    (line,) = queue.rebuilt(queue.send(row, delivered_at=at(12, 1))).lines

    assert line.state == "done"


def test_only_the_line_of_an_item_sent_again_is_below(conn, user, queue):
    again, other = create(conn, user), create(conn, user)
    first = queue.send(queue.row(again, scheduled_for=at(10, 58)), queue.row(other))
    second = queue.send(queue.row(again, scheduled_for=at(12)), delivered_at=at(12))

    assert [(line.item_id, line.state) for line in queue.rebuilt(first).lines] == [(again, "below"), (other, "live")]
    assert [line.state for line in queue.rebuilt(second).lines] == ["live"]


def test_snooze_all_is_for_two_lines_or_more_with_one_live(conn, user, queue):
    first, second = create(conn, user), create(conn, user)
    one = queue.send(queue.row(create(conn, user)))
    two = queue.send(queue.row(first, "turn"), queue.row(second, "turn", at(11, 1)))

    assert not queue.rebuilt(one).snooze_all
    assert (queue.rebuilt(two).kind, queue.rebuilt(two).snooze_all) == ("turn", True)

    states.done(conn, user, first, "k1", CHANGE)
    assert queue.rebuilt(two).snooze_all
    states.done(conn, user, second, "k2", CHANGE)
    assert not queue.rebuilt(two).snooze_all


def test_a_check_lists_what_was_left_open_the_day_before(conn, admin, user, queue):
    left, closed = create(conn, user), create(conn, user)
    queue.send(queue.row(left), queue.row(closed))
    states.done(conn, user, closed, "k", CHANGE)
    check, row, tomorrow = uuid.uuid4(), uuid.uuid4(), date(2026, 3, 3)
    admin.execute("INSERT INTO daily_check (id, user_id, day) VALUES (%s, %s, %s)", [check, user, tomorrow])
    admin.execute(
        "INSERT INTO outbox (id, user_id, daily_check_id, kind, scheduled_for) VALUES (%s, %s, %s, 'check', %s)",
        [row, user, check, at(9, day=tomorrow)],
    )

    with as_user(conn, user):
        message = messages.new_check(conn, user, queue.rows([row])[0], at(9, day=tomorrow))

    assert (message.kind, message.snooze_all) == ("check", False)
    assert [(line.item_id, line.outbox_id, line.kind, line.state) for line in message.lines] == [
        (left, row, "check", "live")
    ]


def test_a_snoozed_line_has_its_next_reminder(conn, admin, user, queue):
    item_id = create(conn, user)
    message_id = queue.send(queue.row(item_id))
    snoozed(conn, admin, user, item_id)

    (line,) = queue.rebuilt(message_id).lines

    query = "SELECT next_fire_at FROM follow_up WHERE item_id = %s"
    assert line.again_at == admin.execute(query, [item_id]).fetchone()[0]
    assert (line.again_at.tzinfo, line.again_year) == (LIMA, 2026)
