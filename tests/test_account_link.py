"""Writing the account `jobs` copies to. No test reaches Google: the remotes are local directories."""

import json
import logging
import os
import stat
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from brain import account_link, backup
from brain.account_link import Account, OtherRemote
from brain.clock import FixedClock
from brain.google_signin import Token
from test_backup import NOW, config, remote_of  # noqa: F401  fixtures
from test_backup_files import Key, dsn, files_under, key, state  # noqa: F401  fixtures

CLOCK = FixedClock(NOW)
EMAIL, OLD_EMAIL = "new@example.com", "old@example.com"
TOKEN = Token("invented-access", "invented-refresh", "Bearer", NOW + timedelta(hours=1))
STEPS = ("unlink", "request", "config", "account")


def write(state_dir: Path, token: Token = TOKEN, email: str | None = EMAIL, client_id: str = "invented-id"):
    return account_link.write(state_dir, "drive", client_id, "invented-secret", token, email, CLOCK)


def link_old(state_dir: Path) -> str:
    write(state_dir, Token("old-access", "old-refresh", "Bearer", NOW), OLD_EMAIL)
    (state_dir / "backup_request.json").unlink()
    return config_of(state_dir)


def config_of(state_dir: Path) -> str:
    return (state_dir / "rclone.conf").read_text(encoding="utf-8")


def modes(state_dir: Path) -> set[int]:
    return {stat.S_IMODE((state_dir / name).stat().st_mode) for name in ("rclone.conf", "account.json")}


def test_rclone_reads_the_remote_back(state: Path) -> None:
    request_id = write(state)

    command = ["rclone", "--config", str(state / "rclone.conf"), "config", "dump"]
    dump = json.loads(subprocess.run(command, check=True, capture_output=True, timeout=30).stdout)

    assert list(dump) == ["drive"]
    remote = dump["drive"]
    assert (remote["type"], remote["scope"]) == ("drive", "drive.file")
    assert (remote["client_id"], remote["client_secret"]) == ("invented-id", "invented-secret")
    assert json.loads(remote["token"]) == {
        "access_token": "invented-access",
        "token_type": "Bearer",
        "refresh_token": "invented-refresh",
        "expiry": "2026-12-25T09:00:00+00:00",
    }
    assert account_link.account(state) == Account(email=EMAIL)
    assert request_id is not None and backup.requested(state) == request_id


def test_no_address(state: Path) -> None:
    write(state, email=None)

    assert account_link.account(state) == Account()


@pytest.mark.parametrize("umask", [0, 0o022, 0o277])
def test_both_files_are_private_under_any_umask(state: Path, umask: int) -> None:
    before = os.umask(umask)
    try:
        write(state)
    finally:
        os.umask(before)

    assert modes(state) == {0o600}
    assert not list(state.glob("*.tmp"))


def test_a_held_lock_writes_nothing(state: Path) -> None:
    with backup.lock(state):
        assert write(state) is None

    assert files_under(state) == ["backup.lock"]


def test_a_second_write_replaces_the_account(state: Path) -> None:
    link_old(state)

    write(state)

    assert "old-" not in config_of(state) and config_of(state).count("[") == 1
    assert account_link.account(state) == Account(email=EMAIL)


@pytest.mark.parametrize("bad", ["a\nservice_account_file = /x", "a\rb", "a\u2028b", "a\n", ""])
def test_a_line_break_is_refused(state: Path, bad: str) -> None:
    for call in (
        lambda: write(state, client_id=bad),
        lambda: write(state, Token(bad, "r", "Bearer", NOW)),
    ):
        with pytest.raises(ValueError, match="line break"):
            call()

    assert files_under(state) == []


@pytest.mark.parametrize(
    "text",
    [
        "[other]\ntype = local\n",
        "[drive]\ntype = drive\n\n[secret]\ntype = crypt\nremote = drive:x\n",
        "# Encrypted rclone configuration File\n\nRCLONE_ENCRYPT_V0:\naW52ZW50ZWQ=\n",
        "\ufeff[other]\ntype = local\n",
        "[drive]\ntype = drive\n[other] ; my disk\n",
    ],
)
def test_another_remote_is_left_alone(state: Path, text: str) -> None:
    (state / "rclone.conf").write_text(text, encoding="utf-8")

    assert account_link.other_remote(state, "drive")
    with pytest.raises(OtherRemote):
        write(state)

    assert config_of(state) == text
    assert files_under(state) == ["backup.lock", "rclone.conf"]


@pytest.mark.parametrize("text", [None, "", "\n \n", "[drive]\ntype = alias\n", "  [drive]  \r\ntype = drive\r\n"])
def test_what_can_be_replaced(state: Path, text: str | None) -> None:
    if text is not None:
        (state / "rclone.conf").write_text(text, encoding="utf-8")

    assert not account_link.other_remote(state, "drive")


def test_bytes_that_are_not_text_are_left_alone(state: Path) -> None:
    (state / "rclone.conf").write_bytes(b"\xff\xfe\x00")

    assert account_link.other_remote(state, "drive")


def stop_at(monkeypatch: pytest.MonkeyPatch, step: str, error: BaseException, after: bool) -> None:
    """Make one step of the order raise, before or after it is done."""

    def wrap(real, matches):
        def stopping(*arguments, **named):
            if not matches(*arguments):
                return real(*arguments, **named)
            if after:
                real(*arguments, **named)
            raise error

        return stopping

    if step == "unlink":
        monkeypatch.setattr(Path, "unlink", wrap(Path.unlink, lambda path: path.name == "account.json"))
    elif step == "request":
        monkeypatch.setattr(backup, "request", wrap(backup.request, lambda *_: True))
    else:
        name = "rclone.conf" if step == "config" else "account.json"
        # `backup.request` renames too, to another name.
        monkeypatch.setattr(Path, "replace", wrap(Path.replace, lambda _, target: Path(target).name == name))


@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize("step", STEPS)
def test_a_stop_never_leaves_the_old_address_beside_the_new_account(
    state: Path, monkeypatch: pytest.MonkeyPatch, step: str, after: bool
) -> None:
    old = link_old(state)
    stop_at(monkeypatch, step, KeyboardInterrupt(), after)

    with pytest.raises(KeyboardInterrupt):
        write(state)
    monkeypatch.undo()

    shown = account_link.account(state)
    if config_of(state) == old:
        assert shown in (Account(email=OLD_EMAIL), Account(by_hand=True))
    else:
        assert shown in (Account(email=EMAIL), Account(by_hand=True))


def test_a_file_left_by_a_killed_write_is_removed(state: Path) -> None:
    (state / "account-new-killed.tmp").write_text("token")

    write(state)

    assert not list(state.glob("*.tmp"))


def test_a_copy_asked_for_by_the_write_goes_with_the_new_account(
    config: backup.Config, state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    used = []

    def copied(_config, state_dir, *_):
        used.append(config_of(state_dir))
        return 1

    monkeypatch.setattr(backup, "_copy", copied)
    monkeypatch.setattr(backup, "_remove_old", lambda *_: None)
    link_old(state)
    request_id = write(state)

    backup.run(config, state, NOW, remote_of(config, state), request=backup.requested(state))

    assert backup.finished(state) == request_id
    assert "invented-refresh" in used[0] and "old-refresh" not in used[0]


@pytest.mark.parametrize("step", ["unlink", "request", "config"])
def test_a_failure_before_the_account_changes_keeps_the_old_one(
    state: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    old = link_old(state)
    stop_at(monkeypatch, step, OSError("invented"), after=False)

    with pytest.raises(OSError, match="invented"):
        write(state)

    assert config_of(state) == old
    assert account_link.account(state) == Account(email=OLD_EMAIL)
    assert backup.requested(state) is None
    assert not list(state.glob("*.tmp"))


@pytest.mark.parametrize("failing", [1, 2])
def test_a_half_written_file_replaces_nothing(state: Path, monkeypatch: pytest.MonkeyPatch, failing: int) -> None:
    old = link_old(state)
    calls, real = [], os.fsync

    def failing_fsync(handle: int) -> None:
        calls.append(handle)
        if len(calls) == failing:
            raise OSError("invented")
        real(handle)

    monkeypatch.setattr(os, "fsync", failing_fsync)

    with pytest.raises(OSError, match="invented"):
        write(state)

    assert config_of(state) == old
    assert account_link.account(state) == Account(email=OLD_EMAIL)
    assert backup.requested(state) is None
    assert not list(state.glob("*.tmp"))


def test_an_address_not_written_is_logged_and_the_account_is_linked(
    state: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    link_old(state)
    caplog.set_level(logging.DEBUG)
    stop_at(monkeypatch, "account", OSError(f"invented {EMAIL}"), after=False)

    request_id = write(state)

    assert request_id is not None and "invented-refresh" in config_of(state)
    assert account_link.account(state) == Account(by_hand=True)
    assert "OSError" in caplog.text and EMAIL not in caplog.text
    assert not list(state.glob("*.tmp"))


def test_the_next_copy_goes_to_the_new_account(
    config: backup.Config, state: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The remote is an `alias` made by hand, so that both accounts are local directories."""
    first, second = tmp_path / "a", tmp_path / "b"
    behind = backup.Config(config.dsn, "drive:copies", config.public_key, 7, 90, config.timeout)

    def alias(directory: Path) -> None:
        (state / "rclone.conf").write_text(f"[drive]\ntype = alias\nremote = {directory}\n", encoding="utf-8")
        (state / "rclone.conf").chmod(0o600)

    def run(now: datetime) -> None:
        backup.run(behind, state, now, remote_of(behind, state))

    alias(first)
    run(NOW)
    kept = files_under(first / "copies")
    alias(second)
    run(NOW + timedelta(hours=1))

    assert files_under(first / "copies") == kept
    assert len(files_under(second / "copies")) == 1 and files_under(second / "copies") != kept
