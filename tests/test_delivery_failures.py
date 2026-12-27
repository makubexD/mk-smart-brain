"""When a send fails (spec-delivery.md section 4; E7, E8, E9, E16)."""

import logging
from datetime import timedelta

import pytest

from brain import delivery, items, states
from brain.channel import Blocked, Misconfigured, Rejected, Sent, Transient, Wait
from brain.clock import FixedClock
from conftest import connect
from test_delivery_due import EVENING, FRIDAY, MADE, MON, TUE, admin, at, conn, create, no_holidays, queue, user  # noqa: F401
from test_delivery_send import RETRY, channel, lines_of, messages_stored, send  # noqa: F401

SECONDS_30 = timedelta(seconds=30)


def state_of(queue, row_id):
    query = "SELECT status, tries, next_try_at, error_code FROM outbox WHERE id = %s"
    return queue.admin.execute(query, [row_id]).fetchone()


def send_single(queue, channel, outbox_ids, now=EVENING):
    return delivery.send_single(queue.conn, queue.user_id, FixedClock(now), channel, {}, outbox_ids, RETRY)


def send_singles(queue, channel, outcome):
    """As the sender does: line by line, stopping at any answer but `Sent` and `Rejected`."""
    answers = []
    for outbox_ids in outcome.rejected_lines:
        answer = send_single(queue, channel, outbox_ids).answer
        answers.append(answer)
        if not isinstance(answer, Sent | Rejected | None):
            break
    return answers


def test_e7_a_wait_then_a_server_error_then_one_message(conn, user, queue, channel):
    row = queue.row(create(conn, user))
    channel.answers = [Wait(30), Transient("502")]

    assert send(queue, channel).retry_at == EVENING + SECONDS_30
    assert state_of(queue, row) == ("pending", 0, EVENING + SECONDS_30, "429")
    assert send(queue, channel, EVENING + SECONDS_30 / 2).answer is None

    later = EVENING + SECONDS_30
    assert send(queue, channel, later).answer == Transient("502")
    assert state_of(queue, row) == ("pending", 1, later + RETRY.first, "502")

    send(queue, channel, later + RETRY.first)

    assert len(channel.calls) == 3
    assert state_of(queue, row) == ("sent", 1, later + RETRY.first, None)
    assert len(messages_stored(queue)) == 1


def test_the_delay_doubles_up_to_the_cap_with_no_limit_of_tries():
    minutes = [RETRY.delay(tries) // timedelta(minutes=1) for tries in (0, 1, 2, 4, 5, 10_000)]

    assert minutes == [1, 2, 4, 16, 30, 30]


def test_an_adapter_that_raises_is_tried_again(conn, user, queue, channel):
    row = queue.row(create(conn, user))
    channel.crash = RuntimeError("x")

    assert send(queue, channel).answer == Transient("RuntimeError")

    assert state_of(queue, row) == ("pending", 1, EVENING + RETRY.first, "RuntimeError")


def test_e9_every_send_failing_changes_no_item(conn, user, queue, channel):
    item_id = create(conn, user)
    row = queue.row(item_id)
    stored = "SELECT i, f FROM item AS i JOIN follow_up AS f ON f.item_id = i.id WHERE i.id = %s"
    before = queue.admin.execute(stored, [item_id]).fetchone()
    channel.answers = [Transient("503")] * 8

    now = EVENING
    for _ in range(8):
        send(queue, channel, now)
        now = state_of(queue, row)[2]

    assert state_of(queue, row)[:2] == ("pending", 8)
    assert queue.admin.execute(stored, [item_id]).fetchone() == before


def test_a_misconfigured_channel_leaves_only_the_code(conn, user, queue, channel):
    row = queue.row(create(conn, user))
    channel.answers = [Misconfigured("401")]

    assert send(queue, channel).answer == Misconfigured("401")

    assert state_of(queue, row) == ("pending", 0, None, "401")


def test_e8_nothing_goes_while_blocked_then_one_line_per_item(conn, admin, user, queue, channel):
    admin.execute(
        "INSERT INTO user_identity (user_id, channel, external_id, linked_at) VALUES (%s, 'telegram', %s, %s)",
        [user, str(user), MADE],
    )
    first, second = create(conn, user), create(conn, user)
    rows = [queue.row(first, at(12)), queue.row(first, at(18)), queue.row(second, at(18, 10))]
    channel.answers = [Blocked()]

    assert send(queue, channel).answer == Blocked()
    blocked_at = "SELECT blocked_at FROM user_identity WHERE user_id = %s"
    assert admin.execute(blocked_at, [user]).fetchone() == (EVENING,)
    assert send(queue, channel).answer is None
    assert len(channel.calls) == 1
    assert {state_of(queue, row)[0] for row in rows} == {"pending"}

    admin.execute("UPDATE user_identity SET blocked_at = NULL WHERE user_id = %s", [user])
    send(queue, channel)

    assert lines_of(channel)[1] == [rows[1], rows[2]]


def test_e16_a_rejected_group_is_sent_line_by_line_and_only_one_line_fails(conn, user, queue, channel):
    item_ids = [create(conn, user) for _ in range(3)]
    first = queue.row(item_ids[0], at(18))
    merged, bad = queue.row(item_ids[1], at(12)), queue.row(item_ids[1], at(18, 10))
    last = queue.row(item_ids[2], at(18, 20))
    channel.rejects = {item_ids[1]}

    outcome = send(queue, channel)

    assert len(outcome.rejected_lines) == 3
    assert messages_stored(queue) == []
    assert {state_of(queue, row) for row in (first, merged, bad, last)} == {("pending", 0, None, None)}

    send_singles(queue, channel, outcome)

    assert state_of(queue, first)[0] == "sent"
    assert state_of(queue, last)[0] == "sent"
    assert state_of(queue, bad) == ("failed", 0, None, "400")
    assert state_of(queue, merged) == ("void", 0, None, None)
    assert len(messages_stored(queue)) == 2


def test_a_wait_holds_the_rows_of_the_next_group_too(conn, user, queue, channel):
    rows = [queue.row(create(conn, user), at(18, minute)) for minute in range(9)]
    channel.answers = [Wait(30)]

    send(queue, channel)

    assert {state_of(queue, row)[2] for row in rows} == {EVENING + SECONDS_30}


def test_a_wait_midway_through_single_lines_stops_them(conn, user, queue, channel):
    rows = [queue.row(create(conn, user), at(18, minute)) for minute in (0, 10, 20)]
    channel.answers = [Rejected("400"), Sent("9"), Wait(30)]

    answers = send_singles(queue, channel, send(queue, channel))

    assert answers == [Sent("9"), Wait(30)]
    assert [state_of(queue, row)[0] for row in rows] == ["sent", "pending", "pending"]
    assert state_of(queue, rows[2])[2] == EVENING + SECONDS_30


def test_an_item_done_before_its_single_send_is_left_out(conn, user, queue, channel):
    item_ids = [create(conn, user) for _ in range(3)]
    rows = [queue.row(item_id, at(18, minute)) for item_id, minute in zip(item_ids, (0, 10, 20), strict=True)]
    channel.answers = [Rejected("400")]
    outcome = send(queue, channel)
    states.done(conn, user, item_ids[1], "k", EVENING)

    answers = send_singles(queue, channel, outcome)

    assert [type(answer) for answer in answers] == [Sent, type(None), Sent]
    assert [state_of(queue, row)[0] for row in rows] == ["sent", "void", "sent"]


def test_a_rejected_question_fails(conn, user, queue, channel):
    row = queue.row(create(conn, user), at(18), "ask")
    channel.answers = [Rejected("400")]

    outcome = send(queue, channel)

    assert outcome.rejected_lines == ()
    assert state_of(queue, row) == ("failed", 0, None, "400")


def test_a_rejected_check_fails(conn, user, queue, channel):
    queue.reminded(create(conn, user))
    check = queue.check(MON, at(18))
    channel.answers = [Rejected("400")]

    outcome = send(queue, channel)

    assert outcome.rejected_lines == ()
    assert state_of(queue, check) == ("failed", 0, None, "400")


def test_a_single_line_is_not_sent_to_a_disabled_user(conn, admin, user, queue, channel):
    row = queue.row(create(conn, user))
    admin.execute("UPDATE app_user SET status = 'disabled' WHERE id = %s", [user])

    assert send_single(queue, channel, [row]) == delivery.Outcome()
    assert channel.calls == []
    assert state_of(queue, row)[0] == "pending"


def test_a_single_line_is_not_sent_while_another_worker_sends(database, conn, user, queue, channel):
    row = queue.row(create(conn, user))

    with connect(database, "app") as holder, holder.transaction():
        holder.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"send:{user}"])

        assert send_single(queue, channel, [row]) == delivery.Outcome()

    assert channel.calls == []
    assert state_of(queue, row)[0] == "pending"


def test_the_logs_hold_no_title(conn, admin, user, queue, channel, caplog):
    item_id = items.create(conn, user, MADE, "Secreto", dates={"on": items.Day(FRIDAY, FRIDAY)}).item_id
    queue.row(item_id)
    admin.execute(
        "INSERT INTO user_identity (user_id, channel, external_id, linked_at) VALUES (%s, 'telegram', %s, %s)",
        [user, str(user), MADE],
    )
    channel.answers = [Wait(1), Transient("502"), Misconfigured("401"), Blocked()]
    caplog.set_level(logging.DEBUG)

    now = EVENING
    for _ in range(4):
        send(queue, channel, now)
        now += timedelta(minutes=2)

    admin.execute("UPDATE user_identity SET blocked_at = NULL WHERE user_id = %s", [user])
    queue.admin.execute("UPDATE outbox SET next_try_at = NULL WHERE user_id = %s AND status = 'pending'", [user])
    channel.answers = [Rejected("400")]
    send(queue, channel, now)

    assert len(channel.calls) == 5
    assert str(user) in caplog.text
    assert "Secreto" not in caplog.text


@pytest.mark.parametrize("held_at", [at(23), at(10, day=TUE)], ids=["sleep", "work"])
def test_a_failed_row_held_for_the_calendar_loses_its_code_and_keeps_its_tries(held_at, conn, user, queue, channel):
    row = queue.row(create(conn, user))
    channel.answers = [Transient("502")]
    send(queue, channel)

    assert send(queue, channel, held_at).answer is None

    status, tries, next_try_at, error_code = state_of(queue, row)
    assert (status, tries, error_code) == ("pending", 1, None)
    assert next_try_at > held_at


def test_a_wait_marks_the_sent_rows_only_and_a_later_send_clears_it(conn, user, queue, channel):
    rows = [queue.row(create(conn, user), at(18, minute)) for minute in range(9)]
    channel.answers = [Wait(30)]

    send(queue, channel)

    assert [state_of(queue, row)[3] for row in rows] == ["429"] * 8 + [None]
    later = EVENING + SECONDS_30
    send(queue, channel, later)
    assert [state_of(queue, row)[3] for row in rows] == [None] * 9


def fail_rows(queue, *row_ids):
    queue.admin.execute("UPDATE outbox SET status = 'failed' WHERE id = ANY(%s)", [list(row_ids)])


def listed(conn, user):
    return [row.id for row in delivery.failed(conn, user)]


@pytest.mark.parametrize("close", ["done", "drop"])
def test_a_closed_items_failed_message_is_not_listed_until_it_is_reopened(conn, user, queue, close):
    item = create(conn, user)
    row = queue.row(item)
    fail_rows(queue, row)
    assert listed(conn, user) == [row]

    if close == "done":
        completion = states.done(conn, user, item, "key", EVENING).completion_id
        assert listed(conn, user) == []
        states.undo_done(conn, user, item, completion, EVENING)
    else:
        states.drop(conn, user, item, EVENING)
        assert listed(conn, user) == []
        states.undo_drop(conn, user, item, EVENING)

    assert listed(conn, user) == [row]


def test_a_failed_morning_check_is_listed(conn, user, queue):
    queue.reminded(create(conn, user))
    check = queue.check(MON, at(18))
    fail_rows(queue, check)

    assert listed(conn, user) == [check]


def test_closed_items_rows_do_not_fill_the_list(conn, user, queue):
    closed = create(conn, user)
    old = [queue.row(closed, at(8)) for _ in range(delivery.LIST_LIMIT)]
    wanted = queue.row(create(conn, user))
    fail_rows(queue, wanted, *old)
    states.done(conn, user, closed, "key", EVENING)

    assert listed(conn, user) == [wanted]
