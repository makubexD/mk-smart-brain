"""Delivery end to end: what `ticker` queues, `sender` sends through a fake channel (spec-delivery.md section 7)."""

import psycopg
import pytest

from brain import sender, states
from brain.channel import Blocked
from brain.clock import FixedClock
from conftest import USER_A, connect
from test_delivery_send import channel  # noqa: F401
from test_sender import settings, slept  # noqa: F401
from test_ticker import at, conn, create, database, no_holidays, run, tick, ticking  # noqa: F401


@pytest.fixture
def send(settings, channel, slept):
    """One pass of the sender at an instant."""
    return lambda instant: sender.run(settings, channel, FixedClock(instant), {}, once=True)


def outbox(database):
    """(kind, status, delivered_at) in the order scheduled."""
    return run(database, "SELECT kind, status, delivered_at FROM outbox ORDER BY scheduled_for, id")


def test_e1_items_due_at_once_go_in_one_message(database, conn, ticking, channel, send):
    items_made = {create(conn) for _ in range(3)}

    assert tick(ticking, at(3, 18)) == 3
    assert send(at(3, 18)) == 1

    ((*_, message),) = channel.calls
    assert {line.item_id for line in message.lines} == items_made
    assert outbox(database) == [("reminder", "sent", at(3, 18))] * 3


def test_e5_an_outage_over_three_firings_gives_one_late_line(database, conn, ticking, channel, send):
    create(conn)
    for day in (3, 4, 5):
        assert tick(ticking, at(day, 18)) == 1

    assert send(at(5, 18)) == 1

    ((*_, message),) = channel.calls
    (line,) = message.lines
    assert (line.late_since, line.count) == (at(3, 18), 3)


def test_e8_a_blocked_bot_gets_nothing_then_one_line_per_item(database, conn, ticking, channel, send):
    run(
        database,
        "INSERT INTO user_identity (user_id, channel, external_id, linked_at) VALUES (%s, 'telegram', 'a', %s)",
        [USER_A, at(2, 10)],
    )
    items_made = {create(conn) for _ in range(2)}
    channel.answers = [Blocked()]
    tick(ticking, at(3, 18))
    send(at(3, 18))
    tick(ticking, at(4, 18))
    assert send(at(4, 18)) == 0
    assert len(channel.calls) == 1

    # As `telegram` does on the user's next message.
    run(database, "UPDATE user_identity SET blocked_at = NULL WHERE user_id = %s", [USER_A])
    assert send(at(4, 18, 1)) == 1

    *_, message = channel.calls[-1]
    assert sorted((line.item_id, line.count) for line in message.lines) == sorted((item, 2) for item in items_made)


def test_e12_a_morning_check_with_all_done_by_send_time_is_not_sent(database, conn, ticking, channel, send):
    item_id = create(conn)
    tick(ticking, at(3, 18))
    send(at(3, 18))
    assert tick(ticking, at(4, 9)) == 1
    states.done(conn, USER_A, item_id, "k", at(4, 9))

    assert send(at(4, 9)) == 0

    assert [what for what, *_ in channel.calls] == ["send", "edit"]
    assert [(kind, status) for kind, status, _ in outbox(database)] == [("reminder", "sent"), ("check", "void")]


def test_a_morning_check_then_a_done_edits_the_reminder_only(database, conn, ticking, channel, send):
    item_id = create(conn)
    tick(ticking, at(3, 18))
    send(at(3, 18))
    tick(ticking, at(4, 9))
    send(at(4, 9))
    states.done(conn, USER_A, item_id, "k", at(4, 10))

    send(at(4, 10))

    assert [(what, message.kind) for what, _, _, message in channel.calls] == [
        ("send", "reminder"),
        ("send", "check"),
        ("edit", "reminder"),
    ]
    what, _, provider_message_id, message = channel.calls[-1]
    assert provider_message_id == "1"
    assert [line.state for line in message.lines] == ["done"]


@pytest.mark.parametrize(
    "query", ["UPDATE outbox SET status = 'void'", "SELECT * FROM sent_message"], ids=["update", "read"]
)
def test_e14_ticker_cannot_update_the_outbox_or_read_a_sent_message(database, query):
    with connect(database, "ticker") as ticker_conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        ticker_conn.execute(query)
