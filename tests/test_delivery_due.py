"""What may be sent now (spec-delivery.md section 3, steps 3 to 5; E3, E6, E12, E15)."""

import uuid
from datetime import date, datetime, time, timedelta
from itertools import count
from zoneinfo import ZoneInfo

import psycopg
import pytest

from brain import availability, delivery, follow_up, follow_up_store, items, schedule, settings, states
from brain.calendar_store import load_calendar_in
from brain.db.session import as_user
from conftest import connect
from seed import SEEDS

LIMA = ZoneInfo("America/Lima")
# Monday 2 March 2026, a working day of the preset week: sleep 22 to 9, work 9 to 18, lunch 13 to 14.
SUN, MON, TUE, FRIDAY = date(2026, 3, 1), date(2026, 3, 2), date(2026, 3, 3), date(2026, 3, 6)


def at(hour: int, minute: int = 0, day: date = MON) -> datetime:
    return datetime.combine(day, time(hour, minute), LIMA)


# Made before work; the sends are after it.
MADE, EVENING = at(8), at(19)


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
        availability.seed_week_in(conn, user_id, MADE)
    return user_id


class Queue:
    """Rows as `ticker` leaves them."""

    def __init__(self, admin, conn, user_id):
        self.admin, self.conn, self.user_id = admin, conn, user_id
        self._numbers = count()

    def row(self, item_id, scheduled_for=EVENING, kind="reminder", next_try_at=None, tries=0):
        attempt, row = uuid.uuid4(), uuid.uuid4()
        follow_up_id = self.admin.execute("SELECT id FROM follow_up WHERE item_id = %s", [item_id]).fetchone()[0]
        self.admin.execute(
            "INSERT INTO follow_up_attempt (id, user_id, follow_up_id, scheduled_for, kind, fired_at)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            # One attempt for each instant of a follow-up.
            [
                attempt,
                self.user_id,
                follow_up_id,
                scheduled_for + timedelta(microseconds=next(self._numbers)),
                kind,
                scheduled_for,
            ],
        )
        self.admin.execute(
            "INSERT INTO outbox (id, user_id, attempt_id, item_id, kind, scheduled_for, next_try_at, tries)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            [row, self.user_id, attempt, item_id, kind, scheduled_for, next_try_at, tries],
        )
        return row

    def check(self, day=MON, scheduled_for=EVENING):
        check, row = uuid.uuid4(), uuid.uuid4()
        self.admin.execute("INSERT INTO daily_check (id, user_id, day) VALUES (%s, %s, %s)", [check, self.user_id, day])
        self.admin.execute(
            "INSERT INTO outbox (id, user_id, daily_check_id, kind, scheduled_for) VALUES (%s, %s, %s, 'check', %s)",
            [row, self.user_id, check, scheduled_for],
        )
        return row

    def reminded(self, item_id, day=SUN):
        """A reminder delivered that day, so that a check has something to ask about."""
        row = self.row(item_id, at(19, day=day))
        self.admin.execute("UPDATE outbox SET status = 'sent', delivered_at = scheduled_for WHERE id = %s", [row])

    def next(self, now=EVENING):
        """The ids of each line of the next message."""
        with as_user(self.conn, self.user_id):
            calendar = load_calendar_in(self.conn, self.user_id, now, {})
            return [[row.id for row in line] for line in delivery.next_group_in(self.conn, self.user_id, now, calendar)]

    def stored(self, row_id):
        query = "SELECT status, next_try_at FROM outbox WHERE id = %s"
        return self.admin.execute(query, [row_id]).fetchone()


@pytest.fixture
def queue(admin, conn, user):
    return Queue(admin, conn, user)


def create(conn, user, on=FRIDAY, **fields):
    return items.create(conn, user, MADE, "x", dates={"on": items.Day(on, on)}, **fields).item_id


def clock_item(conn, user, instant):
    return items.create(conn, user, MADE, "x", dates={"on": items.At(instant)}).item_id


def follow_up_set(admin, item_id, **columns):
    assignments = ", ".join(f"{column} = %s" for column in columns)
    admin.execute(f"UPDATE follow_up SET {assignments} WHERE item_id = %s", [*columns.values(), item_id])


def test_a_due_row_is_a_line(conn, user, queue):
    row = queue.row(create(conn, user))

    assert queue.next() == [[row]]
    assert queue.stored(row) == ("pending", None)


def test_e3_an_item_done_before_the_send_is_left_out(conn, user, queue):
    closed, open_item = create(conn, user), create(conn, user)
    states.done(conn, user, closed, "k", at(18))
    late_row, other = queue.row(closed), queue.row(open_item)

    assert queue.next() == [[other]]
    assert queue.stored(late_row)[0] == "void"


def dropped(c, a, u, i):
    states.drop(c, u, i, at(18))


def snoozed(c, a, u, i):
    follow_up_set(a, i, paused_until=at(10, day=TUE))


def waiting(c, a, u, i):
    other = create(c, u)
    follow_up_set(a, i, waits_for_item_id=other, waits_since=MADE)


def off_turn(c, a, u, i):
    # The user's turn was the week before.
    follow_up_set(a, i, turn_days=7, turn_anchor=date(2026, 2, 23))


@pytest.mark.parametrize("change", [dropped, snoozed, waiting, off_turn])
def test_a_row_of_an_item_that_is_not_to_be_told_is_voided(conn, admin, user, queue, change):
    item_id = create(conn, user)
    change(conn, admin, user, item_id)
    row = queue.row(item_id)

    assert queue.next() == []
    assert queue.stored(row) == ("void", None)


def test_a_waiting_item_far_from_its_deadline_is_voided(conn, admin, user, queue):
    april = date(2026, 4, 30)
    item_id = items.create(conn, user, MADE, "x", dates={"due": items.Day(april, april)}).item_id
    waiting(conn, admin, user, item_id)
    row = queue.row(item_id)

    assert queue.next() == []
    assert queue.stored(row) == ("void", None)


def test_with_no_allowed_instant_a_row_is_held_for_a_while(conn, user, queue, monkeypatch):
    monkeypatch.setattr(schedule.Calendar, "is_allowed", lambda *args, **kwargs: False)
    row = queue.row(create(conn, user))

    assert queue.next() == []
    assert queue.stored(row) == ("pending", EVENING + delivery.NO_INSTANT_DELAY)


def test_a_waiting_item_near_its_deadline_is_told(conn, admin, user, queue):
    item_id = items.create(conn, user, MADE, "x", dates={"due": items.Day(TUE, TUE)}).item_id
    waiting(conn, admin, user, item_id)
    row = queue.row(item_id)

    assert queue.next() == [[row]]


@pytest.mark.parametrize("answer", ["keep", "edit"])
def test_e15_a_question_answered_after_it_was_queued_is_not_sent(conn, user, queue, answer):
    item_id = create(conn, user)
    row = queue.row(item_id, at(18), "ask")
    if answer == "keep":
        follow_up.keep(conn, user, item_id, at(18, 30))
    else:
        items.edit(conn, user, item_id, at(18, 30), note="y")

    assert queue.next() == []
    assert queue.stored(row)[0] == "void"


def test_e6_a_retry_that_reached_sleep_is_held_to_the_next_allowed_instant(conn, user, queue):
    row = queue.row(create(conn, user), at(21, 55), tries=2)

    assert queue.next(at(22, 30)) == []
    # Free time starts after work.
    assert queue.stored(row) == ("pending", at(18, day=TUE))


def test_a_clock_time_not_late_goes_at_work_and_a_late_one_waits(conn, user, queue):
    row = queue.row(clock_item(conn, user, at(11)), at(11))
    assert queue.next(at(11, 15)) == [[row]]

    assert queue.next(at(11, 16)) == []
    # Free time starts after work: lunch is not free for an item that is not urgent.
    assert queue.stored(row) == ("pending", at(18))


def test_an_off_turn_one_off_clock_time_goes_and_a_paced_row_is_voided(conn, admin, user, queue):
    item_id = clock_item(conn, user, at(19, day=FRIDAY))
    off_turn(conn, admin, user, item_id)
    clock = queue.row(item_id, at(19, day=FRIDAY))
    paced = queue.row(item_id, at(18, 50, day=FRIDAY))

    assert queue.next(at(19, day=FRIDAY)) == [[clock]]
    assert queue.stored(paced)[0] == "void"


def test_a_check_goes_on_its_day_while_something_is_open(conn, user, queue):
    queue.reminded(create(conn, user))
    check = queue.check(MON, at(9))

    assert queue.next(at(9, 1)) == [[check]]
    assert queue.next(at(10)) == [[check]]


def test_a_check_is_held_only_by_sleep(conn, user, queue):
    queue.reminded(create(conn, user))
    check = queue.check(MON, at(9))

    assert queue.next(at(8, 59)) == []
    assert queue.stored(check) == ("pending", at(9))


@pytest.mark.parametrize("day, done", [(MON, True), (SUN, False)], ids=["all done", "yesterday's"])
def test_e12_a_check_with_nothing_left_or_past_its_day_is_voided(conn, user, queue, day, done):
    item_id = create(conn, user)
    queue.reminded(item_id, day - timedelta(days=1))
    if done:
        states.done(conn, user, item_id, "k", at(8, 30))
    check = queue.check(day, at(9, day=day))

    assert queue.next(at(9, 30)) == []
    assert queue.stored(check)[0] == "void"


@pytest.mark.parametrize("urgent_at_lunch", [True, False])
def test_an_escalated_retry_at_lunch_follows_the_setting(conn, admin, user, queue, urgent_at_lunch):
    item_id = create(conn, user)
    follow_up_set(admin, item_id, on_ignore="escalate")
    for day in (date(2026, 2, 27), SUN):
        queue.reminded(item_id, day)
    settings.registry.set_value(conn, user, "urgent_at_lunch", urgent_at_lunch, MADE)
    row = queue.row(item_id, at(12, 55), tries=1)

    assert queue.next(at(13, 15)) == ([[row]] if urgent_at_lunch else [])


def test_more_than_the_limit_is_cut_oldest_first(conn, user, queue):
    settings.registry.set_value(conn, user, "group_max_items", 2, MADE)
    rows = [queue.row(create(conn, user), at(18, minute)) for minute in (30, 10, 20)]

    assert queue.next() == [[rows[1]], [rows[2]]]


def test_a_question_and_a_check_are_each_alone(conn, user, queue):
    queue.reminded(create(conn, user))
    ask = queue.row(create(conn, user), at(18), "ask")
    reminder = queue.row(create(conn, user), at(18, 10))
    check = queue.check(MON, at(18, 20))

    assert queue.next() == [[ask]]
    queue.admin.execute("UPDATE outbox SET status = 'sent' WHERE id = %s", [ask])
    assert queue.next() == [[reminder]]
    queue.admin.execute("UPDATE outbox SET status = 'sent' WHERE id = %s", [reminder])
    assert queue.next() == [[check]]


def test_a_backed_off_row_joins_a_new_row_of_the_item(conn, user, queue):
    item_id = create(conn, user)
    old = queue.row(item_id, at(18), next_try_at=at(19, 30), tries=3)
    new = queue.row(item_id)

    (line,) = queue.next()

    assert sorted(line) == sorted([old, new])


def test_an_item_whose_rows_all_wait_is_left(conn, user, queue):
    row = queue.row(create(conn, user), next_try_at=at(19, 1))

    assert queue.next() == []
    assert queue.stored(row) == ("pending", at(19, 1))


def test_an_item_with_a_row_locked_elsewhere_is_left(conn, admin, database, user, queue):
    busy_item = create(conn, user)
    locked, free = queue.row(busy_item, at(18)), queue.row(busy_item)
    other = queue.row(create(conn, user))

    with psycopg.connect(database) as holder:
        holder.execute("SELECT 1 FROM outbox WHERE id = %s FOR UPDATE", [locked])

        assert queue.next() == [[other]]

    assert queue.stored(free) == ("pending", None)


def test_nothing_queued_gives_nothing(queue):
    assert queue.next() == []


def one_hour(admin, item_id, until):
    follow_up_set(admin, item_id, paused_until=until, paused_exact=True)


@pytest.mark.parametrize(("late", "sent"), [(0, True), (120, False)], ids=["on time", "two hours late"])
def test_one_hour_is_sent_in_sleep_only_on_time(conn, admin, user, queue, late, sent):
    until = at(0, 5, TUE)
    item_id = create(conn, user)
    one_hour(admin, item_id, until)
    row = queue.row(item_id, until)

    assert queue.next(until + timedelta(minutes=late)) == ([[row]] if sent else [])
    assert queue.stored(row) == ("pending", None if sent else at(18, day=TUE))


def test_one_hour_is_sent_in_the_other_persons_turn(conn, admin, user, queue):
    item_id = create(conn, user)
    off_turn(conn, admin, user, item_id)
    follow_up_set(admin, item_id, repeat_every=1, repeat_unit="day", repeat_from="date", repeat_anchor=FRIDAY)
    one_hour(admin, item_id, EVENING)
    row = queue.row(item_id)

    assert queue.next() == [[row]]
