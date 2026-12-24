"""Listing what was not delivered and retrying a failed message (spec-delivery.md section 6)."""

import uuid

import pytest

from brain import delivery, states
from brain.errors import NotFound
from test_delivery_due import EVENING, admin, at, conn, create, no_holidays, queue, user  # noqa: F401
from test_delivery_send import channel, send, sent_row  # noqa: F401
from test_sender import other_queue  # noqa: F401


def failed_row(queue, scheduled_for=EVENING, item_id=None):
    row = queue.row(item_id or create(queue.conn, queue.user_id), scheduled_for, tries=2)
    queue.admin.execute("UPDATE outbox SET status = 'failed', error_code = '400' WHERE id = %s", [row])
    return row


def ids(rows):
    return [row.id for row in rows]


def test_each_list_holds_its_own_status_and_user_oldest_first(conn, user, queue, other_queue):
    item_id = create(conn, user)
    later, earlier = queue.row(item_id, at(19)), queue.row(item_id, at(12), next_try_at=at(20), tries=1)
    failed = failed_row(queue)
    queue.reminded(create(conn, user))  # sent: in neither
    other_queue.row(create(conn, other_queue.user_id))
    failed_row(other_queue)

    assert ids(delivery.pending(conn, user)) == [earlier, later]
    assert delivery.pending(conn, user)[0] == delivery.Queued(earlier, item_id, "reminder", at(12), 1, at(20), None)
    (only,) = delivery.failed(conn, user)
    assert (only.id, only.tries, only.error_code) == (failed, 2, "400")


def test_a_list_holds_no_more_than_the_limit(conn, user, queue, monkeypatch):
    monkeypatch.setattr(delivery, "LIST_LIMIT", 2)
    item_id = create(conn, user)
    rows = [queue.row(item_id, at(hour)) for hour in (12, 13, 14)]

    assert ids(delivery.pending(conn, user)) == rows[:2]


def test_retry_changes_a_failed_row_once(conn, user, queue):
    row = failed_row(queue)

    assert delivery.retry(conn, user, row, EVENING) is True
    assert delivery.retry(conn, user, row, EVENING) is False

    (again,) = delivery.pending(conn, user)
    assert (again.id, again.tries, again.next_try_at, again.error_code) == (row, 0, None, None)


def test_a_row_of_another_user_is_not_found(conn, user, queue, other_queue):
    theirs = failed_row(other_queue)

    for outbox_id in (theirs, uuid.uuid4()):
        with pytest.raises(NotFound):
            delivery.retry(conn, user, outbox_id, EVENING)

    assert sent_row(other_queue, theirs)[0] == "failed"


def test_a_retried_row_of_a_done_item_is_voided_at_the_next_send(conn, user, queue, channel):
    item_id = create(conn, user)
    row = failed_row(queue, item_id=item_id)
    states.done(conn, user, item_id, "k", at(18))

    delivery.retry(conn, user, row, EVENING)
    send(queue, channel)

    assert channel.calls == []
    assert sent_row(queue, row)[0] == "void"
