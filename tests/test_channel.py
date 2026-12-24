"""The fake channel every delivery test sends through (spec-delivery.md section 4)."""

import uuid

import pytest

from brain.channel import Blocked, Line, Link, Message, Misconfigured, Rejected, Sent, Transient, Wait
from fake_channel import FakeChannel

USER = uuid.UUID(int=1)
ITEM, OTHER = uuid.UUID(int=10), uuid.UUID(int=11)


def message(*items, title="Foco"):
    lines = tuple(Line(item, uuid.uuid4(), "reminder", title, "live", None, 1, (), ()) for item in items or (ITEM,))
    return Message("reminder", lines, False)


def test_it_answers_in_the_queued_order_then_sent_with_a_new_id():
    queued = [Wait(5), Transient("503"), Misconfigured("401"), Blocked(), Rejected("400")]
    channel = FakeChannel(*queued)

    assert [channel.send(USER, message()) for _ in queued] == queued
    first, second = channel.send(USER, message()), channel.send(USER, message())
    assert isinstance(first, Sent) and isinstance(second, Sent)
    assert first.provider_message_id != second.provider_message_id


def test_it_records_each_send_and_edit():
    channel = FakeChannel()
    sent, edited = message(), message(OTHER)

    answer = channel.send(USER, sent)
    assert channel.edit(USER, answer.provider_message_id, edited) == Sent(answer.provider_message_id)

    assert channel.calls == [("send", USER, None, sent), ("edit", USER, answer.provider_message_id, edited)]


def test_an_edit_takes_the_next_queued_answer():
    channel = FakeChannel(Transient("503"))

    assert channel.edit(USER, "1", message()) == Transient("503")


def test_it_rejects_a_message_with_a_given_item():
    channel = FakeChannel()
    channel.rejects.add(OTHER)

    assert channel.send(USER, message(ITEM, OTHER)) == Rejected("400")
    assert isinstance(channel.send(USER, message(ITEM)), Sent)


def test_it_limits_the_length():
    channel = FakeChannel()
    two = message(ITEM, OTHER, title="12345")

    assert channel.fits(two)
    channel.limit = 10
    assert channel.fits(two)
    channel.limit = 9
    assert not channel.fits(two)


def test_it_says_whom_it_cannot_send_to():
    channel = FakeChannel()
    assert channel.can_send(USER)

    channel.unreachable.add(USER)

    assert not channel.can_send(USER)


def test_it_runs_a_callback_during_a_send():
    channel, seen = FakeChannel(), []
    channel.during_send = lambda: seen.append(len(channel.calls))

    channel.send(USER, message())

    assert seen == [1]


def test_it_crashes_once_after_recording():
    channel = FakeChannel()
    channel.crash = KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        channel.send(USER, message())

    assert len(channel.calls) == 1
    assert isinstance(channel.send(USER, message()), Sent)


def test_a_message_cannot_be_changed():
    with pytest.raises(AttributeError):
        message().kind = "ask"
    assert Link("whatsapp", "https://wa.me/?text=").url.startswith("https://")


def test_a_message_does_not_print_titles_or_links():
    link = Link("whatsapp", "https://wa.me/51999888777?text=Secreto")
    line = Line(ITEM, OTHER, "reminder", "Secreto", "live", None, 1, (), (link,))

    printed = repr(Message("reminder", (line,), False)) + repr(link)

    assert "Secreto" not in printed
    assert "51999888777" not in printed
