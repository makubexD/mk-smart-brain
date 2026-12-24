"""Sending one message (spec-delivery.md sections 3 and 4; E1, E2, E5, E10, E11, E17, E19)."""

from datetime import timedelta

import pytest

from brain import delivery
from brain.channel import Sent
from brain.clock import FixedClock
from conftest import connect
from fake_channel import FakeChannel
from test_delivery_due import EVENING, MON, Queue, admin, at, conn, create, no_holidays, queue, user  # noqa: F401


RETRY = delivery.Retry(timedelta(minutes=1), timedelta(minutes=30))


@pytest.fixture
def channel():
    return FakeChannel()


def send(queue, channel, now=EVENING, conn=None):
    return delivery.send_next(conn or queue.conn, queue.user_id, FixedClock(now), channel, {}, RETRY)


def sent_row(queue, row_id):
    query = "SELECT status, delivered_at, message_id, stale_at FROM outbox WHERE id = %s"
    return queue.admin.execute(query, [row_id]).fetchone()


def messages_stored(queue):
    query = "SELECT id, channel, provider_message_id, sent_at FROM sent_message WHERE user_id = %s ORDER BY sent_at"
    return queue.admin.execute(query, [queue.user_id]).fetchall()


def lines_of(channel):
    """The rows of each line of each message sent."""
    return [[line.outbox_id for line in message.lines] for _, _, _, message in channel.calls]


def test_e1_due_rows_go_in_one_message(conn, user, queue, channel):
    rows = [queue.row(create(conn, user), at(18, minute)) for minute in (0, 10, 20)]

    assert send(queue, channel).answer == Sent("1")

    assert lines_of(channel) == [rows]
    ((message_id, name, provider_id, sent_at),) = messages_stored(queue)
    assert (name, provider_id, sent_at) == ("telegram", "1", EVENING)
    for row in rows:
        assert sent_row(queue, row) == ("sent", EVENING, message_id, None)
    assert send(queue, channel).answer is None
    assert len(channel.calls) == 1


def test_e2_more_than_the_limit_goes_in_two_messages(conn, user, queue, channel):
    rows = [queue.row(create(conn, user), at(18, minute)) for minute in range(9)]

    send(queue, channel)
    send(queue, channel)

    assert lines_of(channel) == [rows[:8], rows[8:]]
    assert {sent_row(queue, row)[0] for row in rows} == {"sent"}


def test_a_group_is_cut_until_it_fits(conn, user, queue, channel):
    rows = [queue.row(create(conn, user), at(18, minute)) for minute in (0, 10, 20)]
    channel.limit = 2  # every title is one character

    send(queue, channel)

    assert lines_of(channel) == [rows[:2]]
    assert sent_row(queue, rows[2])[0] == "pending"


def test_e5_the_rows_of_one_item_go_as_one_late_line(conn, user, queue, channel):
    item_id = create(conn, user)
    rows = [queue.row(item_id, at(hour)) for hour in (12, 15, 18)]

    send(queue, channel)

    ((line,),) = [message.lines for *_, message in channel.calls]
    assert (line.late_since, line.count, line.outbox_id) == (at(12), 3, rows[2])
    ((message_id, *_),) = messages_stored(queue)
    assert [sent_row(queue, row)[:3] for row in rows] == [
        ("merged", EVENING, message_id),
        ("merged", EVENING, message_id),
        ("sent", EVENING, message_id),
    ]


def test_e10_a_crash_after_the_send_repeats_that_message_once(conn, user, queue, channel):
    row = queue.row(create(conn, user))
    channel.crash = KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        send(queue, channel)
    assert sent_row(queue, row) == ("pending", None, None, None)
    assert messages_stored(queue) == []

    send(queue, channel)
    send(queue, channel)

    assert lines_of(channel) == [[row], [row]]
    assert sent_row(queue, row)[0] == "sent"


def test_e11_a_second_worker_sends_nothing_during_a_send(database, conn, user, queue, channel):
    rows = [queue.row(create(conn, user), at(18, minute)) for minute in range(9)]
    new_item = create(conn, user)
    late, seen = [], []

    with connect(database, "app") as second:

        def second_worker():
            channel.during_send = None
            # Queued after the first worker locked its rows, so only the lock on sending keeps the second off it.
            late.append(queue.row(new_item))
            seen.append(send(queue, channel, conn=second))

        channel.during_send = second_worker
        send(queue, channel)

    assert seen == [delivery.Outcome()]
    assert lines_of(channel) == [rows[:8]]
    assert [sent_row(queue, row)[0] for row in (rows[8], *late)] == ["pending", "pending"]


def test_only_the_old_line_of_an_item_sent_again_is_marked(conn, user, queue, channel):
    again, other = create(conn, user), create(conn, user)
    old, untouched = queue.row(again, at(18)), queue.row(other, at(18, 10))
    send(queue, channel)

    new = queue.row(again, at(19, 30))
    send(queue, channel, at(19, 30))

    assert sent_row(queue, old)[3] == at(19, 30)
    assert sent_row(queue, untouched)[3] is None
    assert sent_row(queue, new)[3] is None


def test_a_check_is_never_marked(conn, user, queue, channel):
    item_id = create(conn, user)
    queue.reminded(item_id)
    check = queue.check(MON, at(18))
    send(queue, channel)

    queue.row(item_id, at(19, 30))
    send(queue, channel, at(19, 30))

    assert [message.kind for *_, message in channel.calls] == ["check", "reminder"]
    assert sent_row(queue, check)[0] == "sent"
    assert sent_row(queue, check)[3] is None


def disabled(admin, user):
    admin.execute("UPDATE app_user SET status = 'disabled' WHERE id = %s", [user])


def blocked(admin, user):
    admin.execute(
        "INSERT INTO user_identity (user_id, channel, external_id, linked_at, blocked_at)"
        " VALUES (%s, 'telegram', %s, %s, %s)",
        [user, str(user), EVENING, EVENING],
    )


def unreachable(admin, user):
    """Set on the channel by the test."""


@pytest.mark.parametrize("change", [disabled, blocked, unreachable])
def test_a_user_who_cannot_be_sent_to_keeps_the_rows(conn, admin, user, queue, channel, change):
    row = queue.row(create(conn, user))
    change(admin, user)
    if change is unreachable:
        channel.unreachable.add(user)

    assert send(queue, channel).answer is None

    assert channel.calls == []
    assert sent_row(queue, row) == ("pending", None, None, None)
