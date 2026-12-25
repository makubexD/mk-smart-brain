"""The pass of the sender (spec-delivery.md sections 2 to 4)."""

import logging
import uuid
from pathlib import Path
from datetime import timedelta

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from brain import __main__ as cli
from brain import availability, delivery, sender, states
from brain.channel import Misconfigured, Rejected, Transient, Wait
from brain.clock import FixedClock
from brain.config import ConfigError
from brain.db.session import as_user
from conftest import PASSWORDS
from fake_bot_api import FakeBotApi
from seed import SEEDS
from test_delivery_due import EVENING, MADE, Queue, admin, at, conn, create, no_holidays, queue, user  # noqa: F401
from test_delivery_send import channel, lines_of, sent_row  # noqa: F401

POLL_SECONDS, GAP_SECONDS = 10, 1
TOKEN = "123:invented-token"


@pytest.fixture
def database(fresh_database):
    """The sender visits every user: rows other tests leave would be sent too."""
    return fresh_database


def dsn(database, role):
    return make_conninfo(database, user=role, password=PASSWORDS[role])


@pytest.fixture
def settings(database):
    return sender.Config(
        dsn(database, "ticker"),
        dsn(database, "app"),
        timedelta(seconds=POLL_SECONDS),
        delivery.Retry(timedelta(minutes=1), timedelta(minutes=30)),
        timedelta(seconds=GAP_SECONDS),
        timedelta(seconds=10),
        TOKEN,
    )


@pytest.fixture
def slept(monkeypatch):
    """The pauses asked for, none of them taken."""
    pauses = []
    monkeypatch.setattr(sender.timer, "sleep", pauses.append)
    return pauses


@pytest.fixture
def other_queue(admin, conn):
    user_id = uuid.uuid4()
    SEEDS["app_user"](admin, user_id)
    with as_user(conn, user_id):
        availability.seed_week_in(conn, user_id, MADE)
    return Queue(admin, conn, user_id)


def run_once(settings, channel, now=EVENING):
    return sender.run(settings, channel, FixedClock(now), {}, once=True)


def row_of(queue, scheduled_for=EVENING):
    return queue.row(create(queue.conn, queue.user_id), scheduled_for)


def users_called(channel):
    return [user_id for _, user_id, _, _ in channel.calls]


def test_each_user_gets_their_own_rows(queue, other_queue, settings, channel, slept):
    own, other = row_of(queue), row_of(other_queue)

    assert run_once(settings, channel) == 2

    called = dict(zip(users_called(channel), lines_of(channel), strict=True))
    assert called == {queue.user_id: [own], other_queue.user_id: [other]}
    assert slept == [GAP_SECONDS] * 2


def test_a_user_with_only_a_marked_row_is_visited(queue, settings, channel, slept):
    item_id = create(queue.conn, queue.user_id)
    queue.row(item_id)
    run_once(settings, channel)
    states.done(queue.conn, queue.user_id, item_id, "k", EVENING)

    assert run_once(settings, channel) == 0

    assert [what for what, *_ in channel.calls] == ["send", "edit"]
    assert slept == [GAP_SECONDS] * 2


def test_a_failure_of_one_user_leaves_the_others(queue, other_queue, settings, channel, slept, caplog):
    first, second = sorted([queue, other_queue], key=lambda each: each.user_id)
    failed, sent = row_of(first), row_of(second)

    def can_send(user_id):
        if user_id == first.user_id:
            raise RuntimeError("Secreto")
        return True

    channel.can_send = can_send

    assert run_once(settings, channel) == 1

    assert (sent_row(first, failed)[0], sent_row(second, sent)[0]) == ("pending", "sent")
    assert str(first.user_id) in caplog.text
    assert "Secreto" not in caplog.text


def test_a_failing_edit_leaves_sending_going(queue, other_queue, settings, channel, slept):
    first, second = sorted([queue, other_queue], key=lambda each: each.user_id)
    item_id = create(first.conn, first.user_id)
    marked = first.row(item_id)
    run_once(settings, channel)
    states.done(first.conn, first.user_id, item_id, "k", EVENING)
    new, other = row_of(first), row_of(second)
    channel.edit = lambda *args: Transient("502")

    assert run_once(settings, channel) == 2

    assert sent_row(first, marked)[3] is not None
    assert (sent_row(first, new)[0], sent_row(second, other)[0]) == ("sent", "sent")


def test_a_transient_send_still_runs_the_edits(queue, settings, channel, slept):
    item_id = create(queue.conn, queue.user_id)
    marked = queue.row(item_id)
    run_once(settings, channel)
    states.done(queue.conn, queue.user_id, item_id, "k", EVENING)
    new = row_of(queue)
    channel.answers = [Transient("502")]

    run_once(settings, channel)

    assert [what for what, *_ in channel.calls] == ["send", "send", "edit"]
    assert sent_row(queue, marked)[3] is None
    assert sent_row(queue, new)[0] == "pending"


class _Stop(BaseException):
    pass


def test_a_held_user_gets_nothing_until_the_instant(queue, settings, channel, monkeypatch):
    held = row_of(queue)
    clock = FixedClock(EVENING)
    sent_at, later = [], []
    channel.answers = [Wait(60)]
    channel.during_send = lambda: sent_at.append(clock.now())

    def sleeper(seconds):
        if seconds != POLL_SECONDS:
            return
        if not later:
            # Queued during the wait, with nothing holding it in the table.
            later.append(row_of(queue, EVENING + timedelta(seconds=30)))
        clock.advance(timedelta(seconds=seconds))
        if clock.now() > EVENING + timedelta(seconds=60):
            raise _Stop

    monkeypatch.setattr(sender.timer, "sleep", sleeper)

    with pytest.raises(_Stop):
        sender.run(settings, channel, clock, {})

    assert sent_at == [EVENING, EVENING + timedelta(seconds=60)]
    assert lines_of(channel)[1] == [held, *later]


def test_a_misconfigured_channel_ends_the_pass(queue, other_queue, settings, channel, slept):
    row_of(queue)
    row_of(other_queue)
    channel.answers = [Misconfigured("401")]

    assert run_once(settings, channel) == 0

    assert len(channel.calls) == 1


def test_a_transient_failure_ends_the_messages_of_that_user(queue, settings, channel, slept):
    for minute in range(9):
        row_of(queue, at(18, minute))
    channel.answers = [Transient("502")]

    run_once(settings, channel)

    assert len(channel.calls) == 1


def test_the_gap_is_kept_between_single_lines(queue, settings, channel, slept):
    rows = [row_of(queue, at(18, minute)) for minute in (0, 10, 20)]
    channel.answers = [Rejected("400")]

    assert run_once(settings, channel) == 3

    assert len(channel.calls) == 4
    assert slept == [GAP_SECONDS] * 4
    assert {sent_row(queue, row)[0] for row in rows} == {"sent"}


def test_once_makes_one_pass_and_does_not_wait(queue, settings, channel, slept):
    assert run_once(settings, channel) == 0

    assert slept == []


def test_a_database_error_connects_again(database, settings, channel, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    passes = []

    def users(conn, now):
        passes.append(conn)
        if len(passes) == 1:
            raise psycopg.OperationalError("Secreto")
        raise _Stop

    pauses = []
    monkeypatch.setattr(sender, "_users_with_work", users)
    monkeypatch.setattr(sender.timer, "sleep", pauses.append)

    with pytest.raises(_Stop):
        sender.run(settings, channel, FixedClock(EVENING), {})

    assert passes[0] is not passes[1]
    assert pauses == [POLL_SECONDS]
    assert "database error=OperationalError" in caplog.text
    assert "Secreto" not in caplog.text


@pytest.mark.parametrize("key", ["ticker_dsn", "app_dsn"])
def test_a_superuser_dsn_is_refused(database, settings, channel, key):
    wrong = sender.Config(**{**vars(settings), key: database})

    with pytest.raises(ConfigError, match=f"{key} does not connect as") as error:
        run_once(wrong, channel)

    assert database not in str(error.value)


def test_the_configuration_does_not_print_its_dsns(settings):
    assert PASSWORDS["app"] not in repr(settings)


@pytest.fixture
def config_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    tmp_path.chmod(0o700)
    monkeypatch.setenv("BRAIN_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("BRAIN_BOT_TOKEN", raising=False)
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    monkeypatch.setenv("BRAIN_STATE_DIR", str(state))
    return tmp_path


def write_settings(directory: Path, **values: str) -> None:
    path = directory / "sender.toml"
    path.write_text("".join(f'{key} = "{value}"\n' for key, value in values.items()), encoding="utf-8")
    path.chmod(0o600)


def test_the_token_comes_from_the_variable_before_the_file(config_directory, monkeypatch):
    write_settings(config_directory, ticker_dsn="t", app_dsn="a", bot_token="of the file")

    assert sender.load_config().bot_token == "of the file"
    monkeypatch.setenv("BRAIN_BOT_TOKEN", TOKEN)
    assert sender.load_config().bot_token == TOKEN
    assert TOKEN not in repr(sender.load_config())


def test_a_missing_token_is_named_without_any_value(config_directory):
    write_settings(config_directory, ticker_dsn="secret-ticker", app_dsn="secret-app")

    with pytest.raises(ConfigError, match="bot_token") as caught:
        sender.load_config()

    assert "secret" not in str(caught.value)


def test_only_its_own_keys_of_the_file_are_read(config_directory):
    write_settings(config_directory, ticker_dsn="t", app_dsn="a", bot_token=TOKEN, owner_dsn="")

    settings = sender.load_config()

    assert (settings.ticker_dsn, settings.app_dsn) == ("t", "a")
    assert not hasattr(settings, "owner_dsn")


def test_the_command_sends_what_is_due_through_telegram(
    config_directory, database, admin, queue, slept, monkeypatch, capsys
):
    write_settings(config_directory, ticker_dsn=dsn(database, "ticker"), app_dsn=dsn(database, "app"), bot_token=TOKEN)
    SEEDS["user_identity"](admin, queue.user_id)
    row = row_of(queue)
    fake = FakeBotApi()
    client = fake.client()
    monkeypatch.setattr(cli.httpx, "Client", lambda: client)
    monkeypatch.setattr(cli, "SystemClock", lambda: FixedClock(EVENING))
    monkeypatch.setattr(cli.logging, "basicConfig", lambda **kwargs: None)

    assert cli.main(["sender", "--once"]) == 0

    assert capsys.readouterr().out == "sent: 1\n"
    assert [method for method, _ in fake.calls] == ["sendMessage"]
    assert sent_row(queue, row)[0] == "sent"
