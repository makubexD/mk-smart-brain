from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

import pytest

from brain import backup_schedule, backup_text
from brain.account_link import Account

ZONE = ZoneInfo("America/Lima")
NOW = datetime(2026, 12, 26, 15, 0, tzinfo=UTC)  # 10:00 in Lima
THREE = time(3, 0)
ADDRESS = "someone@example.com"


def at_local(year, month, day, hour=3):
    return datetime(year, month, day, hour, 0, tzinfo=ZONE).astimezone(UTC)


def shown(ok_at=None, size=None, failed=False, account=None, frequency="daily", at=THREE):
    return backup_text.screen(ok_at, size, failed, account, frequency, at, NOW, ZONE)


def lines(**values):
    return shown(**values)[0].split("\n")


def datas(keyboard):
    return [[button["callback_data"] for button in row] for row in keyboard]


def words(keyboard):
    return [[button["text"] for button in row] for row in keyboard]


def test_the_whole_screen():
    text, keyboard = shown(at_local(2026, 12, 26), 2_400_000, account=Account(email=ADDRESS))

    assert text == (f"Copia de seguridad\nÚltima: hoy 03:00 · 2,4 MB\nCuenta: {ADDRESS}\nFrecuencia: diaria, 03:00")
    assert words(keyboard) == [["Copiar ahora"], ["Frecuencia", "Hora"], ["Cambiar cuenta"], ["‹ Volver"]]
    assert datas(keyboard) == [["bk:n"], ["bk:f", "bk:h"], ["bk:a"], ["cf:l"]]


@pytest.mark.parametrize(
    "made, when",
    [
        (at_local(2026, 12, 26), "hoy 03:00"),
        (at_local(2026, 12, 25, 23), "ayer 23:00"),
        (at_local(2026, 12, 22), "mar 22 dic 03:00"),
        (at_local(2025, 12, 22), "lun 22 dic 2025 03:00"),
    ],
    ids=["today", "yesterday", "older", "last year"],
)
def test_the_last_copy_says_its_day_in_the_zone(made, when):
    assert lines(ok_at=made)[1] == f"Última: {when}"


def test_no_copy_yet():
    assert lines()[1] == "Última: todavía ninguna"


@pytest.mark.parametrize(
    "made, last", [(None, "Última: todavía ninguna"), (at_local(2026, 12, 26), "Última: hoy 03:00 · 1 KB")]
)
def test_a_failed_attempt_has_its_line_under_the_last_copy(made, last):
    size = None if made is None else 1000

    assert lines(ok_at=made, size=size, failed=True)[1:3] == [last, "⚠️ El último intento falló."]


@pytest.mark.parametrize(
    "account, line",
    [
        (None, "Cuenta: sin cuenta"),
        (Account(by_hand=True), "Cuenta: enlazada a mano"),
        (Account(), "Cuenta: enlazada"),
        (Account(email=ADDRESS), f"Cuenta: {ADDRESS}"),
    ],
    ids=["not linked", "by hand", "no address", "address"],
)
def test_the_account_line(account, line):
    assert lines(account=account)[2] == line


def test_an_account_does_not_show_its_address_in_its_repr():
    assert ADDRESS not in repr(Account(email=ADDRESS))


@pytest.mark.parametrize(
    "frequency, line",
    [
        ("every_6h", "Frecuencia: cada 6 horas, 03:00"),
        ("daily", "Frecuencia: diaria, 03:00"),
        ("weekly", "Frecuencia: semanal, 03:00"),
        ("monthly", "Frecuencia: mensual, 03:00"),
        ("never", "Frecuencia: nunca"),
    ],
)
def test_the_frequency_line(frequency, line):
    assert lines(frequency=frequency)[-1] == line


@pytest.mark.parametrize(
    "size, text",
    [
        (0, "0 bytes"),
        (999, "999 bytes"),
        (1_000, "1 KB"),
        (1_500_000, "1,5 MB"),
        (2_400_000, "2,4 MB"),
        (3_000_000_000, "3 GB"),
        (999_999, "1 MB"),  # rounds up into the next unit
    ],
)
def test_size_text(size, text):
    assert backup_text.size_text(size) == text


def test_the_frequencies():
    text, keyboard = backup_text.frequencies()

    assert text == "¿Cada cuánto?"
    assert words(keyboard) == [["Cada 6 horas", "Diaria"], ["Semanal", "Mensual"], ["Nunca"], ["‹ Volver"]]
    assert datas(keyboard) == [
        ["bk:q:every_6h", "bk:q:daily"],
        ["bk:q:weekly", "bk:q:monthly"],
        ["bk:q:never"],
        ["bk:s"],
    ]
    offered = [data.split(":")[2] for row in datas(keyboard)[:-1] for data in row]
    assert tuple(offered) == backup_schedule.FREQUENCIES


def test_the_24_hours_go_4_a_row():
    text, keyboard = backup_text.hours()

    assert text == "¿Desde qué hora?"
    assert [len(row) for row in keyboard] == [4] * 6 + [1]
    assert [word for row in words(keyboard)[:-1] for word in row] == [f"{hour:02d}" for hour in range(24)]
    assert [data for row in datas(keyboard)[:-1] for data in row] == [f"bk:t:{hour}" for hour in range(24)]
    assert datas(keyboard)[-1] == ["bk:s"]


def test_never_is_confirmed():
    text, keyboard = backup_text.confirm_never()

    assert text == "¿No hacer más copias automáticas? Las que ya hay se quedan."
    assert words(keyboard) == [["Sí, no hacer copias", "‹ Volver"]]
    assert datas(keyboard) == [["bk:q:never:1", "bk:f"]]


def test_every_button_is_at_most_64_bytes():
    screens = [shown(), backup_text.frequencies(), backup_text.hours(), backup_text.confirm_never()]

    assert all(len(data.encode()) <= 64 for _, keyboard in screens for row in datas(keyboard) for data in row)
