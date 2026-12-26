"""«Copiar ahora» and what `bot` says when the copy ends (operations B18)."""

import json
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest

from brain import backup, backup_notices, bot, callbacks, run_state
from brain.clock import FixedClock
from test_backup_notices import NONE_YET
from test_bot_updates import fake, handlers, make, refusal, sender_id, sent_texts  # noqa: F401  fixtures
from test_delivery_due import EVENING, TUE, admin, at, conn, user  # noqa: F401  fixtures
from test_lost_updates import clock, database, owner, poll, start  # noqa: F401  fixtures

ASKING = "Pido la copia. Te aviso cuando esté."
DONE = "Copia hecha: 2,4 MB."
FAILED = "⚠️ No pude hacer la copia."
LINK_FIRST = "Primero enlaza una cuenta con «Cambiar cuenta»."
MINUTE = timedelta(minutes=1)
# The preset week works from 9 to 18, Monday to Friday.
AT_WORK = at(11, day=TUE)
CHAT = 5


@pytest.fixture(autouse=True)
def linked(tmp_path: Path) -> None:
    (tmp_path / "rclone.conf").write_text("[drive]\n")


def copy_tap(loop, user, conn, clock: FixedClock) -> str:
    """Tap «Copiar ahora» through the real handlers, with the loop's recorder; what it says."""
    chat = bot.ChatHandlers(clock, {}, loop.record)
    message = {"message_id": 7, "chat": {"id": CHAT}}
    out = chat.tap(conn, user, {"data": callbacks.pack(callbacks.BACKUP, callbacks.BACKUP_NOW), "message": message})
    [call] = out.calls
    assert call.method == "sendMessage" and out.toast is None
    return call.params["text"]


def asked_id(directory: Path) -> str | None:
    return run_state.read(directory, "bot").get("backup_asked")


def finish(directory: Path, request: str | None, ok: bool = True, at_: datetime = EVENING) -> None:
    values = {"backup_request_done": request, "backup_request_ok": ok}
    if ok:
        values |= {"backup_ok_at": at_.isoformat(), "backup_ok_size": 2_400_000}
    else:
        values |= {"backup_failed_at": at_.isoformat()}
    (directory / "backup.json").write_text(json.dumps(values))


def test_a_tap_asks_once_and_the_result_comes_once(owner, start, fake, clock, conn, user, tmp_path):
    loop = start()

    assert copy_tap(loop, user, conn, clock) == ASKING
    first = backup.requested(tmp_path)
    assert copy_tap(loop, user, conn, clock) == ASKING

    assert backup.requested(tmp_path) == first == asked_id(tmp_path)
    finish(tmp_path, first)
    poll(loop, clock, EVENING)
    poll(loop, clock, EVENING + MINUTE)
    assert sent_texts(fake) == [DONE]
    assert asked_id(tmp_path) is None


def test_a_tap_after_the_copy_ended_keeps_its_result(owner, start, fake, clock, conn, user, tmp_path):
    loop = start()
    copy_tap(loop, user, conn, clock)
    first = asked_id(tmp_path)
    finish(tmp_path, first)

    copy_tap(loop, user, conn, clock)
    poll(loop, clock, EVENING)

    assert asked_id(tmp_path) is None and backup.requested(tmp_path) is None
    assert sent_texts(fake) == [DONE]


def test_a_tap_long_after_the_copy_ended_keeps_its_result(owner, start, fake, clock, conn, user, tmp_path):
    loop = start()
    copy_tap(loop, user, conn, clock)
    first = asked_id(tmp_path)
    finish(tmp_path, first)
    clock.set(clock.now() + 31 * MINUTE)

    copy_tap(loop, user, conn, clock)

    assert asked_id(tmp_path) == first and backup.requested(tmp_path) is None


@pytest.mark.parametrize("trouble", ["file lost", "asked another", "too old"])
def test_a_tap_makes_a_new_request_when_the_old_one_is_no_use(owner, start, conn, user, clock, tmp_path, trouble):
    loop = start()
    copy_tap(loop, user, conn, clock)
    first = backup.requested(tmp_path)
    if trouble == "file lost":
        (tmp_path / "backup_request.json").unlink()
    elif trouble == "asked another":
        loop.record.update(backup_asked="something else")
    else:
        clock.set(clock.now() + timedelta(minutes=30))

    copy_tap(loop, user, conn, clock)

    assert backup.requested(tmp_path) == asked_id(tmp_path) != first


def test_a_tap_just_under_30_minutes_later_keeps_the_request(owner, start, conn, user, clock, tmp_path):
    loop = start()
    copy_tap(loop, user, conn, clock)
    first = backup.requested(tmp_path)
    clock.set(clock.now() + timedelta(minutes=29))

    copy_tap(loop, user, conn, clock)

    assert backup.requested(tmp_path) == first


def test_with_no_account_it_asks_for_one(owner, start, conn, user, clock, tmp_path):
    (tmp_path / "rclone.conf").unlink()
    loop = start()

    assert copy_tap(loop, user, conn, clock) == LINK_FIRST
    assert backup.requested(tmp_path) is None and asked_id(tmp_path) is None


def test_a_request_that_cannot_be_written_says_it_failed(owner, start, conn, user, clock, tmp_path):
    (tmp_path / "backup_request.json").mkdir()
    loop = start()

    assert copy_tap(loop, user, conn, clock) == FAILED
    assert asked_id(tmp_path) is None


def test_a_result_refused_with_429_is_sent_once_at_a_later_poll(owner, start, fake, clock, conn, user, tmp_path):
    loop = start()
    copy_tap(loop, user, conn, clock)
    finish(tmp_path, asked_id(tmp_path))
    fake.replies = [httpx.Response(200, json={"ok": True, "result": []}), refusal(429)]

    poll(loop, clock, EVENING)
    assert asked_id(tmp_path) is not None
    poll(loop, clock, EVENING + MINUTE)
    poll(loop, clock, EVENING + 2 * MINUTE)

    assert sent_texts(fake) == [DONE, DONE]  # the refused one and the one that arrived
    assert asked_id(tmp_path) is None


def test_the_asked_id_survives_a_cycle_and_a_restart(owner, start, fake, clock, conn, user, tmp_path):
    loop = start()
    copy_tap(loop, user, conn, clock)
    first = asked_id(tmp_path)

    loop.record.cycle()
    assert asked_id(tmp_path) == first
    finish(tmp_path, first)
    poll(start(), clock, EVENING)

    assert sent_texts(fake) == [DONE]


def test_a_failure_is_told_once_in_work_hours_too(owner, start, fake, clock, conn, user, tmp_path):
    clock.set(AT_WORK)
    loop = start()
    copy_tap(loop, user, conn, clock)
    finish(tmp_path, asked_id(tmp_path), ok=False, at_=AT_WORK)

    poll(loop, clock, AT_WORK)
    poll(loop, clock, at(19, day=TUE))

    assert sent_texts(fake) == [FAILED]


def test_the_failing_notice_waits_while_the_result_is_unsent(owner, start, fake, clock, conn, user, tmp_path):
    loop = start()
    copy_tap(loop, user, conn, clock)
    finish(tmp_path, asked_id(tmp_path), ok=False)
    fake.replies = [httpx.Response(200, json={"ok": True, "result": []}), refusal(401)]

    poll(loop, clock, EVENING)
    assert NONE_YET not in sent_texts(fake)
    poll(loop, clock, EVENING + MINUTE)
    poll(loop, clock, EVENING + 2 * MINUTE)

    assert sent_texts(fake) == [FAILED, FAILED]


def test_a_file_that_changes_while_the_result_goes_sends_one_message(
    owner, start, fake, clock, conn, user, tmp_path, monkeypatch
):
    loop = start()
    copy_tap(loop, user, conn, clock)
    finish(tmp_path, asked_id(tmp_path), ok=False)
    real = loop.api.call

    def call(method, params, **kwargs):
        if method == "sendMessage":
            finish(tmp_path, "another", ok=False, at_=EVENING + MINUTE)
        return real(method, params, **kwargs)

    monkeypatch.setattr(loop.api, "call", call)

    poll(loop, clock, EVENING)

    assert sent_texts(fake) == [FAILED]


def test_the_end_of_another_request_sends_nothing(owner, start, fake, clock, conn, user, tmp_path):
    loop = start()
    copy_tap(loop, user, conn, clock)
    finish(tmp_path, "another")

    poll(loop, clock, EVENING)

    assert sent_texts(fake) == [] and asked_id(tmp_path) is not None


def test_a_success_with_no_size_still_says_it_was_made(owner, start, fake, clock, conn, user, tmp_path):
    loop = start()
    copy_tap(loop, user, conn, clock)
    values = {"backup_request_done": asked_id(tmp_path), "backup_request_ok": True, "backup_ok_size": "big"}
    (tmp_path / "backup.json").write_text(json.dumps(values))

    poll(loop, clock, EVENING)

    assert sent_texts(fake) == ["Copia hecha."]


def poll_timeout(loop, fake, clock: FixedClock, now: datetime) -> float:
    poll(loop, clock, now)
    return [params["timeout"] for method, params in fake.calls if method == "getUpdates"][-1]


def test_the_poll_is_short_only_while_it_waits(owner, start, fake, clock, conn, user, tmp_path):
    loop = start()
    assert poll_timeout(loop, fake, clock, EVENING) == 30
    copy_tap(loop, user, conn, clock)

    assert poll_timeout(loop, fake, clock, EVENING + MINUTE) == 5
    assert poll_timeout(loop, fake, clock, EVENING + 31 * MINUTE) == 30


def test_the_poll_is_long_again_once_told(owner, start, fake, clock, conn, user, tmp_path):
    loop = start()
    copy_tap(loop, user, conn, clock)
    finish(tmp_path, asked_id(tmp_path))
    poll(loop, clock, EVENING)

    assert poll_timeout(loop, fake, clock, EVENING + MINUTE) == 30


def test_the_two_keys_are_written_together(tmp_path):
    record = run_state.Recorder(tmp_path, "bot", FixedClock(EVENING))

    backup_notices.ask(record, "abc", EVENING)

    assert (record.get("backup_asked"), record.get("backup_asked_at")) == ("abc", EVENING.isoformat())
    assert backup_notices.waiting(record, EVENING + MINUTE, timedelta(minutes=30))
    assert not backup_notices.waiting(record, EVENING + timedelta(minutes=30), timedelta(minutes=30))
