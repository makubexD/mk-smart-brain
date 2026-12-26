"""«Copia de seguridad» in the chat, for the owner only (operations B17)."""

import json
import uuid
from datetime import time, timedelta
from pathlib import Path

import pytest

from brain import account_link, bot, callbacks, run_state, settings
from brain.account_link import Account
from brain.clock import FixedClock
from test_messages import LATER, admin, conn, create, no_holidays, user  # noqa: F401  fixtures
from test_screens import CHAT, GONE, MESSAGE_ID, data_of, edited, other, send, tap  # noqa: F401  fixtures

ROW, NEVER, YES = "Copia de seguridad", "Nunca", "Sí, no hacer copias"
ACTIONS = [
    (callbacks.BACKUP_SHOW,),
    (callbacks.BACKUP_FREQUENCIES,),
    (callbacks.BACKUP_SET_FREQUENCY, "weekly"),
    (callbacks.BACKUP_HOURS,),
    (callbacks.BACKUP_SET_HOUR, 5),
    (callbacks.BACKUP_NOW,),
    (callbacks.BACKUP_ACCOUNT,),
]


@pytest.fixture
def database(fresh_database: str) -> str:
    """One owner at most: no other test's users."""
    return fresh_database


@pytest.fixture(autouse=True)
def owner(admin, user):
    admin.execute("UPDATE app_user SET is_owner = true WHERE id = %s", [user])


@pytest.fixture
def state_dir(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture
def handlers(state_dir):
    clock = FixedClock(LATER)
    return bot.ChatHandlers(clock, {}, run_state.Recorder(state_dir, "bot", clock))


@pytest.fixture
def screen(send, tap):
    """The screen, reached through `/ajustes`."""

    def screen():
        _, keyboard = send("/ajustes")
        return edited(tap(data_of(keyboard, ROW)))

    return screen


def stored(admin, user_id: uuid.UUID) -> dict[str, object]:
    query = "SELECT key, value FROM user_setting WHERE user_id = %s"
    return dict(admin.execute(query, [user_id]).fetchall())


def data(*parts) -> str:
    return callbacks.pack(callbacks.BACKUP, *parts)


def write(state_dir: Path, name: str, content: object) -> None:
    text = content if isinstance(content, str) else json.dumps(content)
    (state_dir / name).write_text(text, encoding="utf-8")


def test_the_owner_sees_the_row_and_the_screen(screen):
    text, keyboard = screen()

    assert text == ("Copia de seguridad\nÚltima: todavía ninguna\nCuenta: sin cuenta\nFrecuencia: diaria, 03:00")
    assert data_of(keyboard, "Copiar ahora") == data(callbacks.BACKUP_NOW)


def test_the_screen_shows_what_the_state_files_hold(screen, state_dir):
    made = LATER - timedelta(minutes=5)
    write(
        state_dir,
        "backup.json",
        {"backup_ok_at": made.isoformat(), "backup_ok_size": 2_400_000, "backup_failed_at": LATER.isoformat()},
    )
    write(state_dir, "rclone.conf", "[drive]\n")
    write(state_dir, "account.json", {"email": "someone@example.com"})

    lines = screen()[0].split("\n")

    assert lines[1].startswith("Última: hoy ") and lines[1].endswith(" · 2,4 MB")
    assert lines[2:4] == ["⚠️ El último intento falló.", "Cuenta: someone@example.com"]


def test_damaged_state_reads_as_no_copy(screen, state_dir):
    write(state_dir, "backup.json", "{not json")

    assert screen()[0].split("\n")[1] == "Última: todavía ninguna"


def test_a_size_that_is_no_number_is_left_out(screen, state_dir):
    write(state_dir, "backup.json", {"backup_ok_at": LATER.isoformat(), "backup_ok_size": "big"})

    assert "·" not in screen()[0]


@pytest.mark.parametrize(
    "files, account",
    [
        ({}, None),
        ({"account.json": {"email": "someone@example.com"}}, None),
        ({"rclone.conf": ""}, Account(by_hand=True)),
        ({"rclone.conf": "", "account.json": {"email": "someone@example.com"}}, Account(email="someone@example.com")),
        ({"rclone.conf": "", "account.json": {"email": None}}, Account()),
        ({"rclone.conf": "", "account.json": {"email": 5}}, Account()),
        ({"rclone.conf": "", "account.json": "{not json"}, Account()),
    ],
    ids=["nothing", "address but not linked", "by hand", "address", "no address", "not a text", "damaged"],
)
def test_the_account_is_read_from_the_state_files(state_dir, files, account):
    for name, content in files.items():
        write(state_dir, name, content)

    assert account_link.account(state_dir) == account


def test_another_user_sees_no_row(admin, user, other, send):
    admin.execute("UPDATE app_user SET is_owner = false WHERE id = %s", [user])
    admin.execute("UPDATE app_user SET is_owner = true WHERE id = %s", [other])

    _, keyboard = send("/ajustes")

    assert ROW not in [button["text"] for row in keyboard for button in row]


@pytest.mark.parametrize("parts", ACTIONS, ids=[parts[0] for parts in ACTIONS])
def test_another_user_gets_nothing_from_any_action(handlers, conn, admin, other, parts):
    out = handlers.tap(conn, other, {"data": data(*parts), "message": {"message_id": MESSAGE_ID, "chat": {"id": CHAT}}})

    assert (out.toast, out.calls, stored(admin, other)) == (GONE, (), {})


@pytest.mark.parametrize("label, frequency", [
    ("Cada 6 horas", "every_6h"), ("Diaria", "daily"), ("Semanal", "weekly"), ("Mensual", "monthly")
])  # fmt: skip
def test_each_frequency_is_stored_and_the_screen_shown(screen, tap, admin, user, label, frequency):
    _, keyboard = screen()
    _, keyboard = edited(tap(data_of(keyboard, "Frecuencia")))

    for _ in range(2):
        text, _keyboard = edited(tap(data_of(keyboard, label)))

        assert text.startswith("Copia de seguridad")
        assert stored(admin, user) == {"backup_frequency": frequency}


def test_never_stores_nothing_until_it_is_confirmed(tap, admin, user):
    _, keyboard = edited(tap(data(callbacks.BACKUP_FREQUENCIES)))
    text, keyboard = edited(tap(data_of(keyboard, NEVER)))

    assert text.startswith("¿No hacer más copias automáticas?")
    assert stored(admin, user) == {}

    text, _ = edited(tap(data_of(keyboard, YES)))

    assert text.endswith("Frecuencia: nunca")
    assert stored(admin, user) == {"backup_frequency": "never"}


@pytest.mark.parametrize("label, stored_as", [("00", "00:00"), ("23", "23:00")])
def test_the_hour_is_stored(tap, admin, user, label, stored_as):
    _, keyboard = edited(tap(data(callbacks.BACKUP_HOURS)))

    for _ in range(2):
        text, _keyboard = edited(tap(data_of(keyboard, label)))

        assert text.endswith(f"Frecuencia: diaria, {stored_as}")
        assert stored(admin, user) == {"backup_time": stored_as}


def test_the_screen_shows_the_stored_hour_and_frequency(screen, conn, user):
    settings.registry.set_value(conn, user, "backup_frequency", "monthly", LATER)
    settings.registry.set_value(conn, user, "backup_time", time(22, 0), LATER)

    assert screen()[0].endswith("Frecuencia: mensual, 22:00")


@pytest.mark.parametrize(
    "parts",
    [
        (callbacks.BACKUP_SET_HOUR, "24"),
        (callbacks.BACKUP_SET_HOUR, "-1"),
        (callbacks.BACKUP_SET_HOUR, "٣"),
        (callbacks.BACKUP_SET_HOUR,),
        (callbacks.BACKUP_SET_FREQUENCY, "daily2"),
        (callbacks.BACKUP_SET_FREQUENCY, "daily", "1"),
        (callbacks.BACKUP_SET_FREQUENCY, "never", "2"),
        (callbacks.BACKUP_SET_FREQUENCY,),
        ("?",),
        (),
    ],
    ids=str,
)
def test_a_button_that_names_nothing_writes_nothing(tap, admin, user, parts):
    out = tap(data(*parts))

    assert (out.toast, out.calls, stored(admin, user)) == (GONE, (), {})


def test_without_a_recorder_the_tap_is_gone(conn, user, admin):
    handlers = bot.ChatHandlers(FixedClock(LATER), {})
    message = {"message_id": MESSAGE_ID, "chat": {"id": CHAT}}

    out = handlers.tap(conn, user, {"data": data(callbacks.BACKUP_SHOW), "message": message})

    assert (out.toast, out.calls) == (GONE, ())
