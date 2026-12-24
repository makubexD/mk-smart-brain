"""Editing a message already sent (spec-delivery.md sections 3 and 4; E4, E17, E18, E19)."""

import threading
import time
from datetime import timedelta

import pytest

from brain import delivery, follow_up, states
from brain.channel import Blocked, Misconfigured, Rejected, Sent, Transient, Wait
from brain.clock import FixedClock
from conftest import connect
from test_delivery_due import EVENING, MADE, MON, admin, at, conn, create, no_holidays, queue, user  # noqa: F401
from test_delivery_send import blocked, channel, disabled, send, sent_row, unreachable  # noqa: F401

# How long a test waits for a second session to reach a lock.
LOCK_TIMEOUT_SECONDS = 10


def edit(queue, channel, now=EVENING):
    return delivery.edit_next(queue.conn, queue.user_id, FixedClock(now), channel)


def edits(channel):
    """The line states of each edit, by item."""
    edited = [message for what, _, _, message in channel.calls if what == "edit"]
    return [{line.item_id: line.state for line in message.lines} for message in edited]


class Tap:
    """An operation of the user on a second connection, started while the sender holds its locks."""

    def __init__(self, database, admin, operation):
        self.database, self.admin, self.operation = database, admin, operation
        self.thread = self.result = None

    def __call__(self):
        second = connect(self.database, "app")

        def run():
            with second:
                self.result = self.operation(second)

        self.thread = threading.Thread(target=run)
        self.thread.start()
        waiting = "SELECT wait_event_type = 'Lock' FROM pg_stat_activity WHERE pid = %s"
        deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
        while not self.admin.execute(waiting, [second.info.backend_pid]).fetchone()[0]:
            assert self.thread.is_alive() and time.monotonic() < deadline, "the tap did not wait for the sender"
            time.sleep(0.01)

    def join(self):
        self.thread.join(LOCK_TIMEOUT_SECONDS)
        assert not self.thread.is_alive()
        return self.result


@pytest.mark.parametrize("repeats", [False, True], ids=["a one-off", "a repeating item"])
def test_e4_done_during_the_send_waits_and_the_message_is_edited(database, conn, admin, user, queue, channel, repeats):
    item_id = create(conn, user)
    if repeats:
        follow_up.set_repeat(conn, user, item_id, MADE, 1, "week")
    row = queue.row(item_id)
    tap = Tap(database, admin, lambda second: states.done(second, user, item_id, "k", EVENING))
    channel.during_send = tap

    send(queue, channel)
    tap.join()

    assert sent_row(queue, row)[0] == "sent"
    assert sent_row(queue, row)[3] == EVENING
    edit(queue, channel)
    assert edits(channel) == [{item_id: "done"}]
    assert sent_row(queue, row)[3] is None


def test_e17_the_old_line_points_down_and_the_others_stay(conn, user, queue, channel):
    again, other = create(conn, user), create(conn, user)
    queue.row(again, at(18))
    queue.row(other, at(18, 10))
    send(queue, channel)
    queue.row(again, at(19, 30))
    send(queue, channel, at(19, 30))

    assert edit(queue, channel, at(19, 30)).answer == Sent("1")

    assert edits(channel) == [{again: "below", other: "live"}]


def test_e18_a_rejected_edit_leaves_the_new_message_and_the_rows(conn, user, queue, channel):
    item_id = create(conn, user)
    old = queue.row(item_id, at(18))
    send(queue, channel)
    new = queue.row(item_id, at(19, 30))
    send(queue, channel, at(19, 30))
    channel.answers = [Rejected("400")]

    assert edit(queue, channel, at(19, 30)).answer == Rejected("400")

    assert [sent_row(queue, row)[0] for row in (old, new)] == ["sent", "sent"]
    assert sent_row(queue, old)[3] is None
    assert edit(queue, channel, at(19, 30)).answer is None


def test_e19_the_check_keeps_its_tick(conn, user, queue, channel):
    item_id = create(conn, user)
    queue.reminded(item_id)
    queue.check(MON, at(18))
    send(queue, channel)
    queue.row(item_id, at(19, 30))
    send(queue, channel, at(19, 30))

    assert edit(queue, channel, at(19, 30)).answer is None
    assert edits(channel) == []


def marked_row(conn, user, queue, channel):
    """A row sent, its item done since."""
    item_id = create(conn, user)
    row = queue.row(item_id)
    send(queue, channel)
    states.done(conn, user, item_id, "k", EVENING)
    return item_id, row


def test_a_second_pass_edits_nothing(conn, user, queue, channel):
    marked_row(conn, user, queue, channel)

    edit(queue, channel)

    assert edit(queue, channel).answer is None
    assert len(edits(channel)) == 1


@pytest.mark.parametrize("answer", [Wait(30), Transient("502"), Misconfigured("401"), Blocked()], ids=repr)
def test_a_failed_edit_keeps_the_mark(conn, admin, user, queue, channel, answer):
    _, row = marked_row(conn, user, queue, channel)
    channel.answers = [answer]

    outcome = edit(queue, channel)

    assert outcome.answer == answer
    assert outcome.retry_at == (EVENING + timedelta(seconds=30) if answer == Wait(30) else None)
    assert sent_row(queue, row)[0] == "sent"
    assert sent_row(queue, row)[3] == EVENING


def test_an_adapter_that_raises_keeps_the_mark(conn, user, queue, channel):
    _, row = marked_row(conn, user, queue, channel)
    channel.crash = RuntimeError("x")

    assert edit(queue, channel).answer == Transient("RuntimeError")
    assert sent_row(queue, row)[3] == EVENING


def test_an_edit_that_always_fails_is_given_up_after_a_day(conn, user, queue, channel):
    _, row = marked_row(conn, user, queue, channel)
    channel.answers = [Transient("502")] * 2

    edit(queue, channel, EVENING + timedelta(hours=23))
    assert sent_row(queue, row)[3] == EVENING

    edit(queue, channel, EVENING + timedelta(hours=25))
    assert sent_row(queue, row)[3] is None
    assert edit(queue, channel, EVENING + timedelta(hours=25)).answer is None


def test_a_tap_during_an_edit_marks_the_row_again(database, conn, admin, user, queue, channel):
    item_id = create(conn, user)
    row = queue.row(item_id)
    send(queue, channel)
    completion = states.done(conn, user, item_id, "k", EVENING).completion_id
    tap = Tap(database, admin, lambda second: states.undo_done(second, user, item_id, completion, at(19, 1)))
    send_edit = channel.edit

    def edit_with_a_tap(*args):
        answer = send_edit(*args)
        tap()
        return answer

    channel.edit = edit_with_a_tap
    # A tap that did not wait fails in here, where `_answer_of` would turn it into a `Transient`.
    assert edit(queue, channel).answer == Sent("1")
    tap.join()
    channel.edit = send_edit

    assert sent_row(queue, row)[3] == at(19, 1)
    edit(queue, channel, at(19, 2))
    assert edits(channel) == [{item_id: "done"}, {item_id: "live"}]


@pytest.mark.parametrize("change", [disabled, blocked, unreachable])
def test_a_user_who_cannot_be_sent_to_is_skipped(conn, admin, user, queue, channel, change):
    _, row = marked_row(conn, user, queue, channel)
    change(admin, user)
    if change is unreachable:
        channel.unreachable.add(user)

    assert edit(queue, channel).answer is None
    assert edits(channel) == []
    assert sent_row(queue, row)[3] == EVENING


def test_an_edit_keeps_the_order_of_lines_due_at_once(conn, user, queue, channel):
    item_ids = [create(conn, user) for _ in range(8)]
    for item_id in item_ids:
        queue.row(item_id, at(18))
    send(queue, channel)
    states.done(conn, user, item_ids[0], "k", EVENING)

    edit(queue, channel)

    sent, edited = [[line.item_id for line in message.lines] for *_, message in channel.calls]
    assert edited == sent


def test_a_second_worker_edits_nothing_during_an_edit(database, conn, admin, user, queue, channel):
    _, first = marked_row(conn, user, queue, channel)
    item_id = create(conn, user)
    second_row = queue.row(item_id)
    send(queue, channel)
    send_edit = channel.edit
    seen = []

    with connect(database, "app") as second:

        def edit_with_a_second_worker(*args):
            channel.edit = send_edit
            # Marked longer than the first: a worker that got in would take this one.
            admin.execute("UPDATE outbox SET stale_at = %s WHERE id = %s", [at(18), second_row])
            seen.append(delivery.edit_next(second, user, FixedClock(EVENING), channel))
            return send_edit(*args)

        channel.edit = edit_with_a_second_worker
        edit(queue, channel)

    assert seen == [delivery.Outcome()]
    assert sent_row(queue, first)[3] is None
    assert sent_row(queue, second_row)[3] == at(18)


def test_a_wait_on_an_edit_holds_the_pending_rows(conn, user, queue, channel):
    marked_row(conn, user, queue, channel)
    pending = queue.row(create(conn, user))
    channel.answers = [Wait(30)]

    edit(queue, channel)

    assert queue.stored(pending) == ("pending", EVENING + timedelta(seconds=30))


def test_a_blocked_edit_notes_when(conn, admin, user, queue, channel):
    admin.execute(
        "INSERT INTO user_identity (user_id, channel, external_id, linked_at) VALUES (%s, 'telegram', %s, %s)",
        [user, str(user), MADE],
    )
    marked_row(conn, user, queue, channel)
    channel.answers = [Blocked()]

    edit(queue, channel)

    query = "SELECT blocked_at FROM user_identity WHERE user_id = %s"
    assert admin.execute(query, [user]).fetchone() == (EVENING,)
