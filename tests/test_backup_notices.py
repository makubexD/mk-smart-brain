"""What `bot` says when backups fail and after a restore (B13)."""

import json
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from brain import run_state
from brain.clock import FixedClock
from test_bot_updates import fake, handlers, make, refusal, sender_id, sent_texts  # noqa: F401  fixtures
from test_delivery_due import EVENING, MON, TUE, admin, at, conn, user  # noqa: F401  fixtures
from test_lost_updates import clock, database, owner, poll, start  # noqa: F401  fixtures

# The preset week sleeps from 22 to 9 and works from 9 to 18, Monday to Friday. MON is 2 March 2026.
ASLEEP, AT_WORK, AFTER_WORK = at(23, day=MON), at(11, day=TUE), at(19, day=TUE)
NONE_YET = "⚠️ Todavía no hay ninguna copia de seguridad."
RESTORED = "Recuperé tus datos con la copia del {}.\nLo que escribiste o marcaste después se perdió."
MINUTE = timedelta(minutes=1)


def failing_since(since: str) -> str:
    return f"⚠️ No hay copia de seguridad desde {since}."


def backup_state(directory: Path, failed: datetime | None, ok: datetime | None = None) -> None:
    values = {"backup_failed_at": failed and failed.isoformat(), "backup_ok_at": ok and ok.isoformat()}
    (directory / "backup.json").write_text(json.dumps(values))


def restored_from(directory: Path, made: datetime) -> Path:
    path = directory / "restored.json"
    path.write_text(json.dumps({"backup_at": made.isoformat()}))
    return path


@pytest.mark.parametrize("busy", [ASLEEP, AT_WORK], ids=["asleep", "at work"])
def test_it_waits_until_the_owner_may_be_reminded_and_goes_once(busy, owner, fake, start, clock, tmp_path):  # noqa: F811
    backup_state(tmp_path, failed=busy)
    loop = start()

    poll(loop, clock, busy)
    assert sent_texts(fake) == []
    # Under 24 hours apart, so that no notice of lost updates comes with it.
    poll(loop, clock, AFTER_WORK)
    poll(loop, clock, AFTER_WORK + MINUTE)

    assert sent_texts(fake) == [NONE_YET]


def test_a_good_run_before_it_went_says_nothing(owner, fake, start, clock, tmp_path):  # noqa: F811
    backup_state(tmp_path, failed=ASLEEP)
    loop = start()
    poll(loop, clock, ASLEEP)
    backup_state(tmp_path, failed=None, ok=ASLEEP + MINUTE)

    poll(loop, clock, AFTER_WORK)

    assert sent_texts(fake) == []


def test_a_new_failure_after_a_good_run_is_told_once_more(owner, fake, start, clock, tmp_path):  # noqa: F811
    loop = start()
    backup_state(tmp_path, failed=EVENING - MINUTE)
    poll(loop, clock, EVENING)
    backup_state(tmp_path, failed=None, ok=EVENING)
    poll(loop, clock, EVENING + MINUTE)
    backup_state(tmp_path, failed=EVENING + 2 * MINUTE, ok=EVENING)

    poll(start(), clock, EVENING + 3 * MINUTE)
    poll(start(), clock, EVENING + 4 * MINUTE)

    assert sent_texts(fake) == [NONE_YET, failing_since(f"hoy a las {EVENING:%-H:%M}")]


@pytest.mark.parametrize(
    "ok, said",
    [
        (at(18, day=TUE), "hoy a las 18:00"),
        (at(18, day=MON), "ayer a las 18:00"),
        (at(8, day=date(2026, 2, 24)), "el mar 24 feb a las 8:00"),
        (at(18, day=date(2025, 12, 23)), "el mar 23 dic 2025 a las 18:00"),
    ],
    ids=["today", "yesterday", "older", "last year"],
)
def test_when_the_last_good_one_was(ok, said, owner, fake, start, clock, tmp_path):  # noqa: F811
    backup_state(tmp_path, failed=AFTER_WORK - MINUTE, ok=ok)

    poll(start(), clock, AFTER_WORK)

    assert sent_texts(fake) == [failing_since(said)]


def test_a_restore_is_told_once_and_its_mark_removed(owner, fake, start, clock, tmp_path):  # noqa: F811
    mark = restored_from(tmp_path, at(18, day=date(2026, 2, 24)))
    loop = start()

    poll(loop, clock, AT_WORK)
    assert sent_texts(fake) == [] and mark.exists()
    poll(loop, clock, AFTER_WORK)
    poll(loop, clock, AFTER_WORK + MINUTE)

    assert sent_texts(fake) == [RESTORED.format("mar 24 feb, 18:00")]
    assert not mark.exists()


def test_a_401_keeps_both(owner, fake, start, clock, tmp_path):  # noqa: F811
    mark = restored_from(tmp_path, at(18, day=MON))
    backup_state(tmp_path, failed=AFTER_WORK - MINUTE)
    loop = start()
    none = httpx.Response(200, json={"ok": True, "result": []})
    fake.replies = [none, refusal(401), refusal(401)]

    poll(loop, clock, AFTER_WORK)
    assert mark.exists() and loop.record.get("told_backup_failure") is None
    poll(loop, clock, AFTER_WORK + MINUTE)

    assert sent_texts(fake) == [RESTORED.format("lun 2 mar, 18:00"), NONE_YET] * 2
    assert not mark.exists()


@pytest.mark.parametrize("name", ["backup.json", "restored.json"])
@pytest.mark.parametrize("content", ["{", "[1]", '{"backup_failed_at": "soon", "backup_at": 3}'])
def test_a_damaged_file_says_nothing_and_the_poll_completes(
    name,
    content,
    owner,
    fake,
    start,
    clock,
    tmp_path,  # noqa: F811
):
    (tmp_path / name).write_text(content)
    loop = start()

    poll(loop, clock, AFTER_WORK)

    assert sent_texts(fake) == []
    assert run_state.instant(loop.record.get("last_cycle")) == AFTER_WORK


def test_a_mark_that_cannot_be_removed_is_told_once(
    owner,
    fake,
    start,
    clock,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    mark = restored_from(tmp_path, at(18, day=MON))
    loop = start()
    real = Path.unlink

    def stuck(path: Path, missing_ok: bool = False) -> None:
        if path == mark:
            raise OSError
        real(path, missing_ok)

    monkeypatch.setattr(Path, "unlink", stuck)
    poll(loop, clock, AFTER_WORK)
    poll(loop, clock, AFTER_WORK + MINUTE)

    assert sent_texts(fake) == [RESTORED.format("lun 2 mar, 18:00")]
    # Once it can go, it goes, and a later restore of the same copy is told again.
    monkeypatch.setattr(Path, "unlink", real)
    poll(loop, clock, AFTER_WORK + 2 * MINUTE)
    assert not mark.exists()
    restored_from(tmp_path, at(18, day=MON))
    poll(loop, clock, AFTER_WORK + 3 * MINUTE)

    assert sent_texts(fake) == [RESTORED.format("lun 2 mar, 18:00")] * 2
