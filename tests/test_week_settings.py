"""`/horario` and `/ajustes`."""

import importlib
import pkgutil
import time as clock
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta

import psycopg
import pytest

import brain
from brain import availability, bot, callbacks, follow_up_store, prompts, schedule, screen_text, settings, week_taps
from brain.clock import FixedClock
from brain.db.session import as_user
from brain.schedule import Block
from conftest import connect
from test_answers import chat, prompts_of  # noqa: F401  fixture
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_messages import LATER, LIMA, NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures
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

    # The settings of `operations` have no place in `/ajustes`: they get their own screen.
    listed = {setting.key for setting in settings.registry.settings() if setting.module != "operations"}
    assert listed == set(screen_text.SETTING_KEYS)


WHICH, REMOVE_DAYS = "¿Qué días cambias?", "No en estos días"
EVERY_DAY = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]


def marked(keyboard):
    return [label for row in labels(keyboard)[:2] for label in row]


def blocks_of(conn: psycopg.Connection, user_id: uuid.UUID, kind: str) -> list[tuple]:
    week = availability.week(conn, user_id, LATER, {})
    return [(b.weekdays, b.starts, b.ends) for b in week.blocks if b.kind == kind]


@pytest.fixture
def pick(send, tap):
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


def test_removing_the_working_week_leaves_no_work(pick, conn, user) -> None:
    text, _ = pick("Trabajo", "Lun a vie", REMOVE_DAYS)

    assert "Trabajas" not in text and text.startswith("Tu semana")
    assert blocks_of(conn, user, "work") == []


def test_the_picker_marks_what_was_chosen(pick, tap) -> None:
    _, keyboard = pick("Trabajo", "Elegir días")
    assert marked(keyboard) == EVERY_DAY
    monday = data_of(keyboard, "Lun")

    for _ in range(2):
        _, after = edited(tap(monday))
        assert marked(after) == ["✓ Lun", *EVERY_DAY[1:]]

    _, after = edited(tap(data_of(after, "Mié")))
    assert marked(after) == ["✓ Lun", "Mar", "✓ Mié", *EVERY_DAY[3:]]


def test_removing_one_day_keeps_the_others(pick, conn, user) -> None:
    pick("Trabajo", "Elegir días", "Mié", REMOVE_DAYS)

    [(weekdays, starts, ends)] = blocks_of(conn, user, "work")
    assert (weekdays, starts, ends) == ((1, 2, 4, 5), time(9), time(18))


def test_removing_no_day_says_to_choose_one(pick, tap, conn, user) -> None:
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
def test_a_week_tap_that_names_nothing_writes_nothing(tap, conn, user, parts) -> None:
    before = blocks_of(conn, user, "work")

    out = tap(callbacks.pack(callbacks.WEEK, *parts))

    assert (out.toast, out.calls, blocks_of(conn, user, "work")) == (GONE, (), before)


@pytest.mark.parametrize(
    "parts, weekdays_left",
    [
        (
            (callbacks.SAVE_HOURS, "work", "1", "0800", "1700"),
            [((1,), time(8), time(17)), ((2, 3, 4, 5), time(9), time(18))],
        ),
        ((callbacks.DROP_DAYS, "work", "1"), [((2, 3, 4, 5), time(9), time(18))]),
    ],
    ids=["save hours", "drop days"],
)
def test_a_tap_waits_for_a_change_before_it_reads_the_week(database, conn, admin, user, parts, weekdays_left) -> None:
    saturday = block("work", (6,), (10,), (13,))
    workweek = block("work", (1, 2, 3, 4, 5), (9,), (18,))
    message = {"message_id": 7, "chat": {"id": 1}}
    with connect(database, "app") as second, ThreadPoolExecutor() as pool:
        with as_user(conn, user):
            availability.set_blocks_in(conn, user, NOW, "work", [workweek, saturday])
            other = pool.submit(week_taps.tap, second, user, LATER, {}, list(parts), message)
            deadline = clock.monotonic() + 10
            while not admin.execute("SELECT count(*) FROM pg_locks WHERE NOT granted").fetchone()[0]:
                assert clock.monotonic() < deadline and not other.done(), "the tap did not wait"
                clock.sleep(0.01)
        other.result(timeout=10)

    assert sorted(blocks_of(conn, user, "work")) == sorted([*weekdays_left, ((6,), time(10), time(13))])


SET_HOURS, SAVE, CANCEL = "Poner hora", "Guardar", "Cancelar"
ASK_HOURS = prompts.hinted("¿De qué hora a qué hora? (p. ej. «23 a 7»)")
NO_AWAKE = "Así no te quedaría ninguna hora despierto"


def keyboard_of(chat):
    [params] = [params for method, params in chat.fake.calls if method == "sendMessage"]
    return params["reply_markup"]["inline_keyboard"]


@pytest.fixture
def answer(chat, admin, user):
    """Choose the days, tap «Poner hora» and reply with `text`; the screen that comes back."""

    def answer(kind, days, text):
        chat.tap(callbacks.pack(callbacks.WEEK, callbacks.ASK_HOURS, kind, days))
        assert chat.said() == [ASK_HOURS]
        chat.write(text, to=prompts_of(admin, user)[-1][0])
        [said] = chat.said()
        return said, keyboard_of(chat)

    return answer


MONDAY, TUESDAY, SATURDAY, WORKWEEK = 1, 2, 32, 31


def test_the_answer_shows_the_line_and_writes_nothing(answer, conn, user) -> None:
    before = blocks_of(conn, user, "work")

    text, keyboard = answer("work", WORKWEEK, "de 8 a 5")

    assert text == "Trabajas: lun a vie, 8:00 a 17:00"
    assert labels(keyboard) == [[SAVE, CANCEL]]
    assert blocks_of(conn, user, "work") == before


def test_an_answer_that_is_no_range_is_asked_again(chat, admin, user) -> None:
    chat.tap(callbacks.pack(callbacks.WEEK, callbacks.ASK_HOURS, "work", WORKWEEK))
    chat.write("hola", to=prompts_of(admin, user)[-1][0])

    [said] = chat.said()
    assert said.endswith(ASK_HOURS) and not prompts_of(admin, user)[-1][1]


def test_saving_twice_leaves_one_set_of_blocks(answer, chat, conn, user) -> None:
    _, keyboard = answer("work", WORKWEEK, "de 8 a 5")

    for _ in range(2):
        chat.tap(data_of(keyboard, SAVE))

    assert blocks_of(conn, user, "work") == [((1, 2, 3, 4, 5), time(8), time(17))]


def test_only_the_chosen_days_change(answer, chat, conn, user) -> None:
    _, keyboard = answer("work", SATURDAY, "10 a 13")

    chat.tap(data_of(keyboard, SAVE))

    assert sorted(blocks_of(conn, user, "work")) == [
        ((1, 2, 3, 4, 5), time(9), time(18)),
        ((6,), time(10), time(13)),
    ]


def test_a_week_with_no_minute_awake_is_not_saved(answer, chat, conn, user) -> None:
    _, keyboard = answer("sleep", MONDAY, "23 a 12")
    chat.tap(data_of(keyboard, SAVE))
    before = blocks_of(conn, user, "sleep")
    _, keyboard = answer("sleep", TUESDAY, "12 a 11")

    chat.tap(data_of(keyboard, SAVE))

    [toast] = [params["text"] for method, params in chat.fake.calls if method == "answerCallbackQuery"]
    assert (toast, blocks_of(conn, user, "sleep")) == (NO_AWAKE, before)


def test_the_new_sleep_is_what_wakes_reminders(answer, chat, conn, user) -> None:
    _, keyboard = answer("sleep", 127, "23 a 7")
    chat.tap(data_of(keyboard, SAVE))

    with as_user(conn, user):
        calendar = follow_up_store.calendar_in(conn, user, LATER)

    for hour, minute in ((22, 30), (7, 30)):
        instant = datetime.combine(TODAY, time(hour, minute), LIMA)
        assert calendar.is_allowed(schedule.ItemRules(), instant, urgent=False)


def test_cancel_draws_the_week_again(answer, tap) -> None:
    _, keyboard = answer("work", WORKWEEK, "de 8 a 5")

    text, _ = edited(tap(data_of(keyboard, CANCEL)))

    assert text == "\n".join(PRESET_LINES)


def test_setting_hours_for_no_day_says_to_choose_one(pick, tap) -> None:
    _, keyboard = pick("Trabajo", "Elegir días")

    out = tap(data_of(keyboard, SET_HOURS))

    assert (out.toast, out.calls, out.asks) == (WHICH, (), ())


@pytest.mark.parametrize(
    "parts",
    [("work", "0", "0900", "1800"), ("work", "1", "2400", "1800"), ("work", "1", "0900", "0900"),
     ("work", "1", "900", "1800"), ("nap", "1", "0900", "1800")],
    ids=["no day", "no such hour", "starts as it ends", "three digits", "unknown kind"],
)  # fmt: skip
def test_a_save_that_names_nothing_writes_nothing(tap, conn, user, parts) -> None:
    before = blocks_of(conn, user, "work")

    out = tap(callbacks.pack(callbacks.WEEK, callbacks.SAVE_HOURS, *parts))

    assert (out.toast, out.calls, blocks_of(conn, user, "work")) == (GONE, (), before)


DAY_OFF, WORK_DAY = "Día libre", "Trabajo un día…"
TODAY_OFF, TOMORROW_OFF, OTHER_DAYS = "Hoy", "Mañana", "Otras fechas…"
ASK_OFF, ASK_WORK = prompts.hinted("¿Qué día o fechas no trabajas?"), prompts.hinted("¿Qué día o fechas trabajas?")


@pytest.fixture
def days_off(send, tap):
    """The screen of «Día libre», reached from `/horario`."""

    def days_off():
        return edited(tap(data_of(send("/horario")[1], DAY_OFF)))

    return days_off


def test_no_day_off_yet(days_off) -> None:
    text, keyboard = days_off()

    assert text == "Días libres\nNo hay ninguno"
    assert labels(keyboard) == [[TODAY_OFF, TOMORROW_OFF, OTHER_DAYS], [WORK_DAY], ["‹ Volver"]]


def test_today_off_twice_adds_one(days_off, tap, conn, user) -> None:
    _, keyboard = days_off()

    for _ in range(2):
        text, _keyboard = edited(tap(data_of(keyboard, TODAY_OFF)))

    assert text == "Días libres\n1. lun 2 mar"
    [entry] = availability.week(conn, user, LATER, {}).days
    assert (entry.kind, entry.first_day, entry.last_day) == ("off", TODAY, TODAY)


def test_today_tapped_the_next_day_does_nothing(days_off, conn, user) -> None:
    _, keyboard = days_off()
    later = bot.ChatHandlers(FixedClock(LATER + timedelta(days=1)), {})
    message = {"message_id": 7, "chat": {"id": 1}}

    out = later.tap(conn, user, {"data": data_of(keyboard, TODAY_OFF), "message": message})

    assert (out.toast, out.calls) == (GONE, ())
    assert availability.week(conn, user, LATER, {}).days == []


def test_a_work_day_is_marked(days_off, conn, user) -> None:
    availability.add_day(conn, user, NOW, "work", day(3, 14))

    assert days_off()[0] == "Días libres\n1. sáb 14 mar (trabajo)"


def test_removing_a_change_once(days_off, tap, conn, user) -> None:
    availability.add_day(conn, user, NOW, "off", day(3, 10), day(3, 12))
    availability.add_day(conn, user, NOW, "work", day(3, 14))
    text, keyboard = days_off()
    assert text == "Días libres\n1. 10 al 12 mar\n2. sáb 14 mar (trabajo)"
    remove = data_of(keyboard, "Quitar 1")

    text, _ = edited(tap(remove))

    assert text == "Días libres\n1. sáb 14 mar (trabajo)"
    again = tap(remove)
    assert (again.toast, again.calls) == (GONE, ())
    assert len(availability.week(conn, user, LATER, {}).days) == 1


def test_the_list_holds_a_page_of_changes(days_off, conn, user) -> None:
    settings.registry.set_value(conn, user, "list_page_size", 3, NOW)
    for number in (10, 11, 12, 13):
        availability.add_day(conn, user, NOW, "off", day(3, number))

    assert days_off()[0].count("\n") == 3


@pytest.mark.parametrize(
    "parts",
    [
        (callbacks.OFF_DAY, "0"),
        (callbacks.OFF_DAY, "x"),
        (callbacks.ASK_DAYS, "nap"),
        (callbacks.REMOVE_DAY, "x"),
    ],
    ids=["another day", "no number", "unknown kind", "no id"],
)
def test_a_days_tap_that_names_nothing_writes_nothing(tap, conn, user, parts) -> None:
    out = tap(callbacks.pack(callbacks.WEEK, *parts))

    assert (out.toast, out.calls, out.asks) == (GONE, (), ())
    assert availability.week(conn, user, LATER, {}).days == []


@pytest.mark.parametrize("kind, question", [("off", ASK_OFF), ("work", ASK_WORK)])
def test_typed_dates_are_saved(chat, conn, admin, user, kind, question) -> None:
    chat.tap(callbacks.pack(callbacks.WEEK, callbacks.ASK_DAYS, kind))
    assert chat.said() == [question]

    chat.write("del 24 al 26 de marzo", to=prompts_of(admin, user)[-1][0])
    said = chat.said()
    chat.again()

    assert chat.said() == said and said[0].startswith("Días libres\n1. 24 al 26 mar")
    [entry] = availability.week(conn, user, LATER, {}).days
    assert (entry.kind, entry.first_day, entry.last_day) == (kind, day(3, 24), day(3, 26))


@pytest.mark.parametrize("text", ["del 1 al 3 de marzo de 2025", "vacaciones"], ids=["over", "no date"])
def test_dates_that_are_refused_are_asked_again(chat, conn, admin, user, text) -> None:
    chat.tap(callbacks.pack(callbacks.WEEK, callbacks.ASK_DAYS, "off"))

    chat.write(text, to=prompts_of(admin, user)[-1][0])

    [said] = chat.said()
    assert said.endswith(ASK_OFF) and not prompts_of(admin, user)[-1][1]
    assert availability.week(conn, user, LATER, {}).days == []
