"""`/horario` and `/ajustes`."""

import importlib
import pkgutil
import uuid
from datetime import date, time

import psycopg
import pytest

import brain
from brain import availability, bot, callbacks, screen_text, settings
from brain.clock import FixedClock
from brain.schedule import Block
from test_messages import LATER, NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures
from test_screens import GONE, Send, data_of, edited, send, tap  # noqa: F401  fixtures

# The day of `LATER`, a Monday in March, from which what is coming is counted.
TODAY = LATER.date()


@pytest.fixture
def holidays() -> dict[date, str]:
    return {}


@pytest.fixture
def handlers(holidays: dict[date, str]) -> bot.ChatHandlers:
    return bot.ChatHandlers(FixedClock(LATER), holidays)


def block(kind: str, weekdays: tuple[int, ...], starts: tuple[int, ...], ends: tuple[int, ...]) -> Block:
    return Block(kind, weekdays, time(*starts), time(*ends))


def day(month: int, number: int, year: int = TODAY.year) -> date:
    return date(year, month, number)


def labels(keyboard):
    return [[button["text"] for button in row] for row in keyboard]


PRESET_LINES = [
    "Tu semana",
    "Duermes: todos los días, 22:00 a 9:00",
    "Trabajas: lun a vie, 9:00 a 18:00",
    "Almuerzo: lun a vie, 13:00 a 14:00",
    "Libre: el resto",
]


def test_the_preset_week(send: Send) -> None:

    text, keyboard = send("/horario")

    assert text == "\n".join(PRESET_LINES)
    assert labels(keyboard) == [["Sueño", "Trabajo", "Almuerzo"], ["Día libre", "Viaje"]]


def test_two_hour_ranges_have_a_line_each(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    blocks = [block("work", (1, 2, 3, 4), (9,), (18,)), block("work", (5,), (9,), (15, 30))]
    availability.set_blocks(conn, user, NOW, "work", blocks)

    text = send("/horario")[0]

    assert "Trabajas: lun a jue, 9:00 a 18:00\nTrabajas: vie, 9:00 a 15:30" in text


def test_separate_weekdays_are_named_and_equal_hours_joined(
    send: Send, conn: psycopg.Connection, user: uuid.UUID
) -> None:
    blocks = [block("work", (1,), (9,), (18,)), block("work", (3,), (9,), (18,)), block("work", (6, 7), (9,), (18,))]
    availability.set_blocks(conn, user, NOW, "work", blocks)
    availability.set_blocks(conn, user, NOW, "sleep", [])
    availability.set_blocks(conn, user, NOW, "lunch", [])

    assert send("/horario")[0] == "Tu semana\nTrabajas: lun, mié, sáb, dom, 9:00 a 18:00\nLibre: el resto"


def test_a_kind_with_no_block_has_no_line(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    availability.set_blocks(conn, user, NOW, "sleep", [])

    assert send("/horario")[0] == "\n".join([PRESET_LINES[0], *PRESET_LINES[2:]])


@pytest.mark.parametrize("holidays", [{day(4, 2): "Jueves Santo"}])
def test_what_is_coming(send: Send, conn: psycopg.Connection, user: uuid.UUID, holidays: dict[date, str]) -> None:
    availability.add_day(conn, user, NOW, "off", day(3, 9))
    availability.add_day(conn, user, NOW, "work", day(3, 28), day(4, 2))
    availability.add_trip(conn, user, NOW, day(3, 10), day(3, 15), "Cusco")
    availability.add_trip(conn, user, NOW, day(12, 30), day(1, 2, TODAY.year + 1))

    coming = send("/horario")[0].partition("\n\n")[2].split("\n")

    assert coming == [
        "Próximos días libres: lun 9 mar",
        "Próximos días de trabajo: 28 mar al 2 abr",
        "Próximos viajes: 10 al 15 mar, 30 dic al 2 ene 2027",
        "Próximo feriado: jue 2 abr, Jueves Santo",
    ]


def test_the_settings_of_a_new_user(send: Send) -> None:
    text, keyboard = send("/ajustes")

    lines = text.split("\n")
    assert len([button for row in keyboard for button in row]) == 1 + len(screen_text.SETTING_KEYS)
    assert lines[:4] == ["Ajustes", "1. Zona horaria: America/Lima", "2. Elementos por página: 8", "3. Moneda: PEN"]
    words = [line.partition(". ")[2] for line in lines]
    assert "Repaso de la mañana: sí" in words and "El almuerzo es tiempo libre: no" in words
    assert len(lines) == 2 + len(screen_text.SETTING_KEYS)


def test_a_changed_setting_shows_its_value(send: Send, conn: psycopg.Connection, user: uuid.UUID) -> None:
    settings.registry.set_value(conn, user, "snooze_limit", 5, NOW)

    lines = send("/ajustes")[0].split("\n")
    assert "Límite de posposiciones: 5" in [line.partition(". ")[2] for line in lines]


def test_every_declared_setting_has_a_name() -> None:
    for module in pkgutil.walk_packages(brain.__path__, "brain."):
        importlib.import_module(module.name)

    assert {setting.key for setting in settings.registry.settings()} == set(screen_text.SETTING_KEYS)


WHICH, REMOVE_DAYS = "¿Qué días cambias?", "No en estos días"
EVERY_DAY = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]


def marked(keyboard):
    return [label for row in labels(keyboard)[:2] for label in row]


def blocks_of(conn: psycopg.Connection, user_id: uuid.UUID, kind: str) -> list[tuple]:
    week = availability.week(conn, user_id, LATER, {})
    return [(b.weekdays, b.starts, b.ends) for b in week.blocks if b.kind == kind]


@pytest.fixture
def pick(send, tap):  # noqa: F811
    """Press the buttons in turn, from `/horario`; the screen they leave."""

    def pick(*presses):
        screen = send("/horario")
        for label in presses:
            screen = edited(tap(data_of(screen[1], label)))
        return screen

    return pick


def test_a_kind_shows_its_hours_and_the_groups_of_days(pick) -> None:
    text, keyboard = pick("Trabajo")

    assert text == f"Trabajas: lun a vie, 9:00 a 18:00\n\n{WHICH}"
    assert labels(keyboard) == [["Todos", "Lun a vie", "Sáb y dom"], ["Elegir días"], ["‹ Volver"]]


def test_removing_the_working_week_leaves_no_work(pick, conn, user) -> None:  # noqa: F811
    text, _ = pick("Trabajo", "Lun a vie", REMOVE_DAYS)

    assert "Trabajas" not in text and text.startswith("Tu semana")
    assert blocks_of(conn, user, "work") == []


def test_the_picker_marks_what_was_chosen(pick, tap) -> None:  # noqa: F811
    _, keyboard = pick("Trabajo", "Elegir días")
    assert marked(keyboard) == EVERY_DAY
    monday = data_of(keyboard, "Lun")

    for _ in range(2):
        _, after = edited(tap(monday))
        assert marked(after) == ["✓ Lun", *EVERY_DAY[1:]]

    _, after = edited(tap(data_of(after, "Mié")))
    assert marked(after) == ["✓ Lun", "Mar", "✓ Mié", *EVERY_DAY[3:]]


def test_removing_one_day_keeps_the_others(pick, conn, user) -> None:  # noqa: F811
    pick("Trabajo", "Elegir días", "Mié", REMOVE_DAYS)

    [(weekdays, starts, ends)] = blocks_of(conn, user, "work")
    assert (weekdays, starts, ends) == ((1, 2, 4, 5), time(9), time(18))


def test_removing_no_day_says_to_choose_one(pick, tap, conn, user) -> None:  # noqa: F811
    _, keyboard = pick("Trabajo", "Elegir días")
    before = blocks_of(conn, user, "work")

    out = tap(data_of(keyboard, REMOVE_DAYS))

    assert (out.toast, out.calls, blocks_of(conn, user, "work")) == (WHICH, (), before)


@pytest.mark.parametrize(
    "parts",
    [
        (callbacks.DROP_DAYS, "work", "128"),
        (callbacks.DROP_DAYS, "work", "-1"),
        (callbacks.PICK_DAYS, "nap", "1"),
        (callbacks.WEEK_KIND, "nap"),
        ("?",),
        (),
    ],
    ids=["too many bits", "negative", "unknown kind", "unknown kind of screen", "unknown action", "no action"],
)
def test_a_week_tap_that_names_nothing_writes_nothing(tap, conn, user, parts) -> None:  # noqa: F811
    before = blocks_of(conn, user, "work")

    out = tap(callbacks.pack(callbacks.WEEK, *parts))

    assert (out.toast, out.calls, blocks_of(conn, user, "work")) == (GONE, (), before)
