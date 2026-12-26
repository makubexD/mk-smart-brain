"""«Cambiar cuenta» from the tap to the written account (operations B17 and B18). Google is a fake."""

import json
import logging
import subprocess
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from psycopg.conninfo import make_conninfo

import fake_google
from brain import (
    account_link,
    backup,
    backup_notices,
    bot,
    callbacks,
    capture,
    google_signin,
    pg_tools,
    run_state,
    signin_chat,
)  # fmt: skip
from brain.account_link import Account
from brain.clock import FixedClock
from conftest import PASSWORDS
from fake_google import FakeGoogle
from test_backup_now import CHAT
from test_bot_updates import fake, handlers, make, refusal, sender_id, sent_texts  # noqa: F401  fixtures
from test_delivery_due import EVENING, admin, conn, user  # noqa: F401  fixtures
from test_lost_updates import clock, database, owner, poll, start  # noqa: F401  fixtures
from test_screens import other  # noqa: F401  fixture

CODE = f"Abre {fake_google.VERIFICATION_URL} y escribe: {fake_google.USER_CODE}"
LINKED = f"Cuenta enlazada: {fake_google.EMAIL}. Pido una copia."
UNLINKED = "No se enlazó la cuenta. Toca «Cambiar cuenta» para probar otra vez."
NO_DRIVE = "No se enlazó la cuenta: falta el permiso de Drive."
OTHER_REMOTE = "No puedo cambiar la cuenta: revisa backup_remote en el servidor."
NO_GOOGLE = "No puedo conectar con Google."
NO_CLIENT = "Falta el cliente de Google en el servidor."
BAD_CLIENT = "Google no acepta el cliente: revisa google_client_id en el servidor."
CLIENT_ID, CLIENT_SECRET = "invented-id.apps.googleusercontent.com", "invented-client-secret"
SECRETS = (
    CLIENT_SECRET,
    fake_google.DEVICE_CODE,
    fake_google.USER_CODE,
    fake_google.ACCESS_TOKEN,
    fake_google.REFRESH_TOKEN,
    fake_google.EMAIL,
)
SECOND = timedelta(seconds=1)


class Chat:
    """A bot with a sign-in, its handlers and the fake Google."""

    def __init__(self, loop, user, conn, clock: FixedClock, client_id: str = CLIENT_ID) -> None:
        self.google = FakeGoogle()
        sign_in = signin_chat.SignIn(self.google.client(), client_id, CLIENT_SECRET, "drive", 7.0, loop.record)
        loop.sign_in = sign_in
        self.loop, self.conn, self.clock = loop, conn, clock
        self.user = user
        self.handlers = bot.ChatHandlers(clock, {}, loop.record, sign_in=sign_in)

    def tap(self, *replies, user=None) -> str | None:
        """Tap «Cambiar cuenta»; what is said, or None with a toast only."""
        self.google.replies += replies
        data = callbacks.pack(callbacks.BACKUP, callbacks.BACKUP_ACCOUNT)
        message = {"message_id": 7, "chat": {"id": CHAT}}
        out = self.handlers.tap(self.conn, user or self.user, {"data": data, "message": message})
        return out.calls[0].params["text"] if out.calls else None

    def poll(self, seconds: float, *replies) -> None:
        """One poll of Telegram, `seconds` after the start."""
        self.google.replies += replies
        poll(self.loop, self.clock, EVENING + seconds * SECOND)


@pytest.fixture
def chat(owner, start, user, conn, clock):
    return Chat(start(), user, conn, clock)


def signed_in():
    return fake_google.token(), fake_google.userinfo()


def config_of(directory: Path) -> str:
    return (directory / "rclone.conf").read_text(encoding="utf-8")


def test_the_whole_path(chat, fake, tmp_path) -> None:
    assert chat.tap(fake_google.device_code()) == CODE
    chat.poll(1)  # the interval has not passed
    assert len(chat.google.calls) == 1
    chat.poll(5, fake_google.pending())
    chat.poll(10, *signed_in())
    chat.poll(15)

    assert sent_texts(fake) == [LINKED]
    assert fake_google.REFRESH_TOKEN in config_of(tmp_path)
    assert account_link.account(tmp_path) == Account(email=fake_google.EMAIL)
    requested = backup.requested(tmp_path)
    assert requested is not None and run_state.read(tmp_path, "bot")["backup_asked"] == requested
    assert not chat.google.replies


def test_no_address(chat, fake, tmp_path) -> None:
    chat.tap(fake_google.device_code())
    chat.poll(5, fake_google.token(), fake_google.userinfo(email=None))

    assert sent_texts(fake) == ["Cuenta enlazada. Pido una copia."]
    assert account_link.account(tmp_path) == Account()


@pytest.mark.parametrize(
    ("reply", "said"),
    [
        (fake_google.error(403, "access_denied", "Forbidden"), UNLINKED),
        (fake_google.token(scope="openid"), NO_DRIVE),
    ],
)
def test_refused_is_said_once(chat, fake, tmp_path, reply, said) -> None:
    (tmp_path / "rclone.conf").write_text("[drive]\ntype = drive\n")
    chat.tap(fake_google.device_code())
    chat.poll(5, reply)
    chat.poll(10)

    assert sent_texts(fake) == [said]
    assert config_of(tmp_path) == "[drive]\ntype = drive\n" and backup.requested(tmp_path) is None


def test_an_expired_code_is_said_once(chat, fake) -> None:
    chat.tap(fake_google.device_code(expires_in=60))
    chat.poll(60)
    chat.poll(70)

    assert sent_texts(fake) == [UNLINKED]
    assert len(chat.google.calls) == 1


def test_slow_down_waits_longer(chat) -> None:
    chat.tap(fake_google.device_code())
    chat.poll(5, fake_google.slow_down())
    chat.poll(14)
    assert len(chat.google.calls) == 2
    chat.poll(15, fake_google.pending())
    assert len(chat.google.calls) == 3


def test_no_client(owner, start, user, conn, clock) -> None:
    chat = Chat(start(), user, conn, clock, client_id="")

    assert chat.tap() == NO_CLIENT
    assert chat.google.calls == [] and not chat.loop.sign_in.waiting


def test_google_unreachable_at_the_start(chat) -> None:
    assert chat.tap(httpx.ConnectError("invented")) == NO_GOOGLE
    assert not chat.loop.sign_in.waiting


def test_google_unreachable_during_the_wait_is_tried_again(chat, fake) -> None:
    chat.tap(fake_google.device_code())
    chat.poll(5, httpx.ConnectError("invented"))
    chat.poll(10, *signed_in())

    assert sent_texts(fake) == [LINKED]


def test_a_copy_that_runs_delays_the_write_past_the_expiry(chat, fake, tmp_path) -> None:
    chat.tap(fake_google.device_code(expires_in=60))
    with backup.lock(tmp_path):
        chat.poll(5, *signed_in())
        chat.poll(100)
        assert sent_texts(fake) == [] and not (tmp_path / "rclone.conf").exists()
    chat.poll(105)

    assert sent_texts(fake) == [LINKED]
    assert len(chat.google.calls) == 3


def test_the_poll_is_short_while_it_waits_and_after(chat, fake) -> None:
    def timeout() -> float:
        return [params["timeout"] for method, params in fake.calls if method == "getUpdates"][-1]

    chat.poll(0)
    assert timeout() == 30
    chat.tap(fake_google.device_code())
    chat.poll(1)
    assert timeout() == 5
    chat.poll(5, *signed_in())
    chat.poll(6)
    assert timeout() == 5  # for the result of the copy


def test_a_write_that_fails_is_said_once_and_not_tried_again(chat, fake, tmp_path, caplog) -> None:
    (tmp_path / "backup_request.json").mkdir()
    chat.tap(fake_google.device_code())
    chat.poll(5, *signed_in())
    chat.poll(10)

    assert sent_texts(fake) == [UNLINKED]
    assert not (tmp_path / "rclone.conf").exists() and not chat.loop.sign_in.waiting
    assert "IsADirectoryError" in caplog.text


def test_another_remote_that_appears_during_the_wait(chat, fake, tmp_path) -> None:
    chat.tap(fake_google.device_code())
    (tmp_path / "rclone.conf").write_text("[other]\n")
    chat.poll(5, *signed_in())
    chat.poll(10)

    assert sent_texts(fake) == [OTHER_REMOTE]
    assert config_of(tmp_path) == "[other]\n"


def test_another_remote_starts_nothing(chat, tmp_path, caplog) -> None:
    (tmp_path / "rclone.conf").write_text("[other]\n")

    assert chat.tap() == OTHER_REMOTE
    assert chat.google.calls == [] and not chat.loop.sign_in.waiting
    assert "backup_remote" in caplog.text


def test_a_second_tap_drops_the_first_code(chat, fake) -> None:
    chat.tap(fake_google.device_code())
    chat.tap(fake_google.device_code(device_code="second-device-code"))
    chat.poll(5, fake_google.pending())

    assert chat.google.calls[-1][2]["device_code"] == "second-device-code"
    assert len(chat.google.calls) == 3


def test_an_outcome_that_cannot_be_sent_is_sent_later(chat, fake) -> None:
    chat.tap(fake_google.device_code())
    fake.replies = [httpx.Response(200, json={"ok": True, "result": []}), refusal(429)]
    chat.poll(5, fake_google.error(403, "access_denied", "Forbidden"))
    chat.poll(10)
    chat.poll(15)

    assert sent_texts(fake) == [UNLINKED, UNLINKED]  # the refused one and the one that arrived


def test_an_unforeseen_error_does_not_stop_the_bot(chat, fake) -> None:
    chat.tap(fake_google.device_code())
    chat.poll(5, RuntimeError(fake_google.DEVICE_CODE))

    assert sent_texts(fake) == [UNLINKED] and not chat.loop.sign_in.waiting


@pytest.mark.parametrize("ok", [True, False])
def test_the_result_of_an_earlier_copy_is_told_first(chat, fake, tmp_path, ok) -> None:
    (tmp_path / "rclone.conf").write_text("[drive]\n")
    backup_notices.ask(chat.loop.record, "earlier", EVENING)
    chat.tap(fake_google.device_code())
    with backup.lock(tmp_path):
        chat.poll(5, *signed_in())
    values = {"backup_request_done": "earlier", "backup_request_ok": ok, "backup_ok_size": 5}
    values |= {} if ok else {"backup_failed_at": EVENING.isoformat()}
    (tmp_path / "backup.json").write_text(json.dumps(values))
    chat.poll(10)

    said = "Copia hecha: 5 bytes." if ok else "⚠️ No pude hacer la copia."
    assert sent_texts(fake) == [said, LINKED]


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE app_user SET status = 'disabled' WHERE id = %s",
        "UPDATE user_identity SET external_id = '42' WHERE user_id = %s",
    ],
    ids=["disable", "relink"],
)
def test_a_sign_in_is_dropped_when_the_owner_changes(chat, admin, tmp_path, change) -> None:
    chat.tap(fake_google.device_code())
    admin.execute(change, [chat.user])
    chat.poll(5)
    chat.poll(10)

    assert len(chat.google.calls) == 1 and not chat.loop.sign_in.waiting
    assert not (tmp_path / "rclone.conf").exists()


def test_an_owner_change_while_google_answers_writes_nothing(chat, admin, tmp_path, monkeypatch) -> None:
    def address(*_):
        admin.execute("UPDATE user_identity SET external_id = '43' WHERE user_id = %s", [chat.user])
        return fake_google.EMAIL

    monkeypatch.setattr(google_signin, "email", address)
    chat.tap(fake_google.device_code())
    chat.poll(5, fake_google.token())

    assert not (tmp_path / "rclone.conf").exists() and not chat.loop.sign_in.waiting


def test_a_wrong_client_is_named(chat, caplog) -> None:
    assert chat.tap(fake_google.error(401, "invalid_client", "Unauthorized")) == BAD_CLIENT
    assert "refused the client" in caplog.text


def test_a_clock_gone_back_does_not_stall_the_wait(chat) -> None:
    chat.tap(fake_google.device_code())
    chat.poll(-3600, fake_google.pending())

    assert len(chat.google.calls) == 2


def test_the_second_user_starts_nothing(chat, other) -> None:
    assert chat.tap(user=other) is None
    assert chat.google.calls == [] and not chat.loop.sign_in.waiting


def test_no_secret_reaches_the_logs_the_state_or_the_database(
    chat, fake, user, conn, database, tmp_path, caplog
) -> None:
    title = "Regar las plantas inventadas"
    capture.capture(conn, user, EVENING, title, "telegram", f"{CHAT}:1", said_at=EVENING)
    caplog.set_level(logging.DEBUG)

    chat.tap(fake_google.device_code())
    chat.poll(5, *signed_in())

    assert sent_texts(fake) == [LINKED]
    state = (tmp_path / "bot.json").read_text() + caplog.text
    dsn = make_conninfo(database, user="backup", password=PASSWORDS["backup"])
    dump = tmp_path / "brain.dump"
    subprocess.run(["pg_dump", "--no-password", "-Fc", "-f", str(dump)], env=pg_tools.environment(dsn), check=True)
    sql = subprocess.run(["pg_restore", "-f", "-", str(dump)], check=True, capture_output=True, text=True).stdout
    assert title in sql
    for secret in SECRETS:
        assert secret not in state and secret not in sql
