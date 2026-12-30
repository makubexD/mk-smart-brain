"""«Viaje» of `/horario`: the coming trips, and what adds, changes or removes one."""

import time as clock
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time

import pytest

from brain import answers, availability, callbacks, follow_up_store, items, layout, prompts, states
from brain.db.session import as_user
from conftest import connect
from test_answers import chat, prompts_of, titles  # noqa: F401  fixture
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_messages import LATER, LIMA, NOW, admin, conn, create, no_holidays, user  # noqa: F401  fixtures
from test_screens import GONE, data_of, edited, handlers, send, tap  # noqa: F401  fixtures
from test_week_settings import day, labels

TRIP, NEW, CHANGE, REMOVE, BACK = "Viaje", "Nuevo viaje…", "Cambiar fechas…", "Quitar", "‹ Volver"
REVIEW, PAUSE, KEEP, NEXT = "Revisar", "Pausar", "No", "Siguiente ›"
HINT = "Toca uno para cambiarlo."
ASK = prompts.hinted("¿Qué fechas? (p. ej. «del 10 al 15 de marzo»)")


def trips(conn, user_id):
    return [(t.first_day, t.last_day, t.name) for t in availability.week(conn, user_id, LATER, {}).trips]


@pytest.fixture
def listed(send, tap):
    def listed():
        return edited(tap(data_of(send("/horario")[1], TRIP)))

    return listed


@pytest.fixture
def opened(listed, tap):
    """The screen of the first trip."""

    def opened():
        return edited(tap(data_of(listed()[1], "1")))

    return opened


@pytest.fixture
def reply(chat, admin, user):
    """Tap, take the question, and answer it with `text`."""

    def reply(data, text):
        chat.tap(data)
        assert chat.said() == [ASK]
        chat.write(text, to=prompts_of(admin, user)[-1][0])
        return chat.said()

    return reply


def test_no_trip_yet(listed) -> None:
    text, keyboard = listed()

    assert text == "Viajes\nNo tienes viajes"
    assert labels(keyboard) == [[NEW], [BACK]]


def test_the_coming_trips_are_numbered_and_open(listed, opened, conn, user) -> None:
    availability.add_trip(conn, user, NOW, day(3, 10), day(3, 15), "Cusco")
    availability.add_trip(conn, user, NOW, day(4, 2), day(4, 2))

    text, keyboard = listed()

    assert text == "Viajes\n1. 10 al 15 mar\n2. jue 2 abr"
    assert labels(keyboard) == [["1", "2"], [NEW], [BACK]]
    text, keyboard = opened()
    assert text == "Viaje: 10 al 15 mar"
    assert labels(keyboard) == [[REVIEW, CHANGE], [REMOVE], [BACK]]


def test_a_new_trip_once(listed, reply, chat, conn, user) -> None:
    [said] = reply(data_of(listed()[1], NEW), "del 10 al 15 de marzo")
    chat.again()

    assert said == "Viaje: 10 al 15 mar\n\nNo tienes pendientes" and chat.said() == [said]
    assert trips(conn, user) == [(day(3, 10), day(3, 15), None)]


@pytest.mark.parametrize("text", ["del 1 al 3 de marzo de 2025", "a Cusco"], ids=["over", "no date"])
def test_dates_that_are_refused_are_asked_again(listed, reply, admin, conn, user, text) -> None:
    [said] = reply(data_of(listed()[1], NEW), text)

    assert said.endswith(ASK) and not prompts_of(admin, user)[-1][1]
    assert trips(conn, user) == []


def test_changed_dates_keep_the_name(opened, reply, chat, admin, conn, user) -> None:
    availability.add_trip(conn, user, NOW, day(3, 10), day(3, 15), "Cusco")
    reply(data_of(opened()[1], CHANGE), "quizás")

    chat.write("del 20 al 22 de marzo", to=prompts_of(admin, user)[-1][0])
    said = chat.said()
    chat.again()

    assert said == ["Viaje: 20 al 22 mar\n\nNo tienes pendientes"] == chat.said()
    assert trips(conn, user) == [(day(3, 20), day(3, 22), "Cusco")]


def test_a_trip_is_not_moved_to_the_days_of_another(opened, reply, admin, conn, user) -> None:
    availability.add_trip(conn, user, NOW, day(3, 10), day(3, 15))
    availability.add_trip(conn, user, NOW, day(3, 20), day(3, 22))

    [said] = reply(data_of(opened()[1], CHANGE), "del 20 al 22 de marzo")

    assert said.endswith(ASK) and not prompts_of(admin, user)[-1][1]
    assert trips(conn, user) == [(day(3, 10), day(3, 15), None), (day(3, 20), day(3, 22), None)]


def test_a_removed_trip(opened, tap, chat, admin, conn, user) -> None:
    availability.add_trip(conn, user, NOW, day(3, 10), day(3, 15))
    _, keyboard = opened()
    chat.tap(data_of(keyboard, CHANGE))
    question = prompts_of(admin, user)[-1][0]

    text, _ = edited(tap(data_of(keyboard, REMOVE)))

    assert text == "Viajes\nNo tienes viajes" and trips(conn, user) == []
    for label in (REMOVE, CHANGE):
        out = tap(data_of(keyboard, label))
        assert (out.toast, out.calls, out.asks) == (GONE, (), ())
    chat.write("comprar pilas", to=question)
    assert titles(admin, user) == ["comprar pilas"]
    assert trips(conn, user) == []


def test_an_answer_to_a_trip_being_removed_waits_for_it(database, conn, admin, user) -> None:
    trip_id = availability.add_trip(conn, user, NOW, day(3, 10), day(3, 15)).id
    with as_user(conn, user):
        prompts.add_in(conn, user, NOW, "55", "trip_days", trip_id=trip_id)
    message = {
        "message_id": 101,
        "date": int(LATER.timestamp()),
        "chat": {"id": 1},
        "text": "del 20 al 22 de marzo",
        "reply_to_message": {"message_id": 55},
    }
    with connect(database, "app") as second, ThreadPoolExecutor() as pool:
        with as_user(conn, user):
            follow_up_store.schedule_lock(conn, user)
            answered = pool.submit(answers.reply, second, user, LATER, message)
            deadline = clock.monotonic() + 10
            while not admin.execute("SELECT count(*) FROM pg_locks WHERE NOT granted").fetchone()[0]:
                assert clock.monotonic() < deadline and not answered.done(), "the reply did not wait"
                clock.sleep(0.01)
            availability.remove_trip_in(conn, user, LATER, trip_id)
        assert answered.result(timeout=10) is None

    assert trips(conn, user) == []


@pytest.mark.parametrize(
    "parts",
    [(callbacks.SHOW_TRIP, "x"), (callbacks.CHANGE_TRIP,), (callbacks.REMOVE_TRIP, "x"), ("?",)],
    ids=["no id", "no part", "bad id", "unknown action"],
)
def test_a_trip_tap_that_names_nothing(tap, parts) -> None:
    out = tap(callbacks.pack(callbacks.TRIP, *parts))

    assert (out.toast, out.calls, out.asks) == (GONE, (), ())


def test_an_item_that_needs_home_is_paused_during_the_trip(listed, reply, conn, user) -> None:
    item_id = create(conn, user)
    availability.set_needs_home(conn, user, NOW, item_id, True)
    during = datetime.combine(day(3, 11), time(19), LIMA)
    rules = availability.item_rules(conn, user, item_id)
    with as_user(conn, user):
        assert follow_up_store.calendar_in(conn, user, LATER).is_allowed(rules, during, urgent=False)

    reply(data_of(listed()[1], NEW), "del 10 al 15 de marzo")

    with as_user(conn, user):
        assert not follow_up_store.calendar_in(conn, user, LATER).is_allowed(rules, during, urgent=False)


def add(conn, user_id, title, needs_home=None, due=None):
    dates = {"due": items.Day(due, due)} if due else None
    item_id = items.create(conn, user_id, NOW, title, dates=dates).item_id
    if needs_home is not None:
        availability.set_needs_home(conn, user_id, NOW, item_id, needs_home)
    return item_id


def stored(admin, item_id):
    query = "SELECT needs_home, confirmed_due FROM item_availability WHERE item_id = %s"
    return admin.execute(query, [item_id]).fetchall()


@pytest.fixture
def trip(conn, user):
    return availability.add_trip(conn, user, NOW, day(3, 10), day(3, 15)).id


@pytest.fixture
def reviewed(opened, tap):
    """The review of the first trip."""

    def reviewed():
        return edited(tap(data_of(opened()[1], REVIEW)))

    return reviewed


def test_the_three_lists(trip, reviewed, conn, user) -> None:
    add(conn, user, "Arreglar el foco", needs_home=True)
    add(conn, user, "Pagar la luz", due=day(3, 12))
    add(conn, user, "Escribir a mamá")

    text, keyboard = reviewed()

    assert text == "\n".join([
        "Viaje: 10 al 15 mar", "",
        "Vence en el viaje (sigue)", "1. Pagar la luz (12 mar)", "",
        "Pausa", "2. Arreglar el foco", "",
        "Sigue", "3. Escribir a mamá", "",
        HINT,
    ])  # fmt: skip
    assert labels(keyboard) == [["1", "2", "3"], [BACK]]


def test_an_empty_list_has_no_heading(trip, reviewed, conn, user) -> None:
    add(conn, user, "Escribir a mamá")

    assert reviewed()[0] == f"Viaje: 10 al 15 mar\n\nSigue\n1. Escribir a mamá\n\n{HINT}"


def test_no_open_item(trip, reviewed) -> None:
    text, keyboard = reviewed()

    assert text == "Viaje: 10 al 15 mar\n\nNo tienes pendientes"
    assert labels(keyboard) == [[BACK]]


def test_a_tap_pauses_and_releases_an_undated_item(trip, reviewed, tap, admin, conn, user) -> None:
    item_id = add(conn, user, "Arreglar el foco")
    pause = data_of(reviewed()[1], "1")

    for _ in range(2):
        text, keyboard = edited(tap(pause))
        assert "Pausa\n1. Arreglar el foco" in text

    text, _ = edited(tap(data_of(keyboard, "1")))

    assert "Sigue\n1. Arreglar el foco" in text and stored(admin, item_id) == [(False, None)]


def test_an_item_with_a_due_asks_first(trip, reviewed, tap, admin, conn, user) -> None:
    item_id = add(conn, user, "Pagar la luz", due=day(3, 12))

    text, keyboard = edited(tap(data_of(reviewed()[1], "1")))

    assert text == "«Pagar la luz» vence el jue 12 mar. ¿Pausarlo en este viaje?"
    assert labels(keyboard) == [[PAUSE, KEEP]]
    text, _ = edited(tap(data_of(keyboard, KEEP)))
    assert "Vence en el viaje" in text and stored(admin, item_id) == []

    text, _ = edited(tap(data_of(keyboard, PAUSE)))

    assert "Pausa\n1. Pagar la luz" in text and stored(admin, item_id) == [(True, day(3, 12))]


def test_a_due_that_changed_is_asked_again(trip, reviewed, tap, admin, conn, user) -> None:
    item_id = add(conn, user, "Pagar la luz", due=day(3, 12))
    _, keyboard = edited(tap(data_of(reviewed()[1], "1")))
    items.set_date(conn, user, item_id, NOW, "due", items.Day(day(3, 13), day(3, 13)))

    text, keyboard = edited(tap(data_of(keyboard, PAUSE)))

    assert text == "«Pagar la luz» vence el vie 13 mar. ¿Pausarlo en este viaje?"
    assert stored(admin, item_id) == []
    edited(tap(data_of(keyboard, PAUSE)))
    assert stored(admin, item_id) == [(True, day(3, 13))]


def test_a_tap_stays_on_its_page(trip, reviewed, tap, conn, user) -> None:
    for number in range(10):
        add(conn, user, f"Cosa {number}")
    text, keyboard = reviewed()
    assert text.startswith("Viaje: 10 al 15 mar (1 de 2)") and labels(keyboard)[-2] == [NEXT]

    text, keyboard = edited(tap(data_of(keyboard, NEXT)))
    assert text.startswith("Viaje: 10 al 15 mar (2 de 2)") and "\n2. Cosa " in text
    text, _ = edited(tap(data_of(keyboard, "2")))

    assert text.startswith("Viaje: 10 al 15 mar (2 de 2)")


def test_a_closed_item_and_an_ended_trip(trip, reviewed, tap, admin, conn, user) -> None:
    item_id = add(conn, user, "Arreglar el foco")
    _, keyboard = reviewed()
    states.drop(conn, user, item_id, NOW)

    out = tap(data_of(keyboard, "1"))

    assert (out.toast, out.calls, stored(admin, item_id)) == (GONE, (), [])
    availability.edit_trip(conn, user, NOW, trip, day(1, 10), day(1, 15))
    out = tap(callbacks.pack(callbacks.TRIP, callbacks.REVIEW, trip, 1))
    assert (out.toast, out.calls) == (GONE, ())


def test_long_titles_are_cut_and_every_row_stays(trip, reviewed, conn, user) -> None:
    for number in range(8):
        add(conn, user, "x" * 1000 + str(number))

    text, _ = reviewed()

    assert layout.fits(text) and "8. x" in text and "…" in text


@pytest.mark.parametrize(
    "parts",
    [("v", "0"), ("v", "10000"), ("h", "2", "1"), ("y", "x", "1")],
    ids=["page zero", "page too long", "no such value", "no day"],
)
def test_a_review_tap_that_names_nothing(trip, tap, conn, admin, user, parts) -> None:
    item_id = add(conn, user, "Arreglar el foco")
    action, *rest = parts
    values = [trip, *rest] if action == "v" else [trip, item_id, *rest, "1"]

    out = tap(callbacks.pack(callbacks.TRIP, action, *values))

    assert (out.toast, out.calls, stored(admin, item_id)) == (GONE, (), [])
