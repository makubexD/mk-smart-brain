"""«Viaje» of `/horario`: the coming trips, and what adds, changes or removes one."""

from datetime import datetime, time

import pytest

from brain import availability, callbacks, follow_up_store
from brain.db.session import as_user
from test_answers import chat, prompts_of, titles  # noqa: F401  fixture
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_messages import LATER, LIMA, NOW, admin, conn, create, no_holidays, user  # noqa: F401  fixtures
from test_screens import GONE, data_of, edited, handlers, send, tap  # noqa: F401  fixtures
from test_week_settings import day, keyboard_of, labels

TRIP, NEW, CHANGE, REMOVE, BACK = "Viaje", "Nuevo viaje…", "Cambiar fechas…", "Quitar", "‹ Volver"
ASK = "¿Qué fechas? (p. ej. «del 10 al 15 de marzo»)"


def trips(conn, user_id):  # noqa: F811
    return [(t.first_day, t.last_day, t.name) for t in availability.week(conn, user_id, LATER, {}).trips]


@pytest.fixture
def listed(send, tap):  # noqa: F811
    def listed():
        return edited(tap(data_of(send("/horario")[1], TRIP)))

    return listed


@pytest.fixture
def opened(listed, tap):  # noqa: F811
    """The screen of the first trip."""

    def opened():
        return edited(tap(data_of(listed()[1], "1")))

    return opened


@pytest.fixture
def reply(chat, admin, user):  # noqa: F811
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


def test_the_coming_trips_are_numbered_and_open(listed, opened, conn, user) -> None:  # noqa: F811
    availability.add_trip(conn, user, NOW, day(3, 10), day(3, 15), "Cusco")
    availability.add_trip(conn, user, NOW, day(4, 2), day(4, 2))

    text, keyboard = listed()

    assert text == "Viajes\n1. 10 al 15 mar\n2. jue 2 abr"
    assert labels(keyboard) == [["1", "2"], [NEW], [BACK]]
    text, keyboard = opened()
    assert text == "Viaje: 10 al 15 mar"
    assert labels(keyboard) == [[CHANGE], [REMOVE], [BACK]]


def test_a_new_trip_once(listed, reply, chat, conn, user) -> None:  # noqa: F811
    [said] = reply(data_of(listed()[1], NEW), "del 10 al 15 de marzo")
    chat.again()

    assert said == "Viaje: 10 al 15 mar" and chat.said() == [said]
    assert trips(conn, user) == [(day(3, 10), day(3, 15), None)]


@pytest.mark.parametrize("text", ["del 1 al 3 de marzo de 2025", "a Cusco"], ids=["over", "no date"])
def test_dates_that_are_refused_are_asked_again(listed, reply, admin, conn, user, text) -> None:  # noqa: F811
    [said] = reply(data_of(listed()[1], NEW), text)

    assert said.endswith(ASK) and not prompts_of(admin, user)[-1][1]
    assert trips(conn, user) == []


def test_changed_dates_keep_the_name(opened, reply, chat, admin, conn, user) -> None:  # noqa: F811
    availability.add_trip(conn, user, NOW, day(3, 10), day(3, 15), "Cusco")
    reply(data_of(opened()[1], CHANGE), "quizás")

    chat.write("del 20 al 22 de marzo", to=prompts_of(admin, user)[-1][0])
    said = chat.said()
    chat.again()

    assert said == ["Viaje: 20 al 22 mar"] == chat.said()
    assert trips(conn, user) == [(day(3, 20), day(3, 22), "Cusco")]


def test_a_removed_trip(opened, tap, chat, admin, conn, user) -> None:  # noqa: F811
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


@pytest.mark.parametrize(
    "parts",
    [(callbacks.SHOW_TRIP, "x"), (callbacks.CHANGE_TRIP,), (callbacks.REMOVE_TRIP, "x"), ("?",)],
    ids=["no id", "no part", "bad id", "unknown action"],
)
def test_a_trip_tap_that_names_nothing(tap, parts) -> None:  # noqa: F811
    out = tap(callbacks.pack(callbacks.TRIP, *parts))

    assert (out.toast, out.calls, out.asks) == (GONE, (), ())


def test_an_item_that_needs_home_is_paused_during_the_trip(listed, reply, conn, user) -> None:  # noqa: F811
    item_id = create(conn, user)
    availability.set_needs_home(conn, user, NOW, item_id, True)
    during = datetime.combine(day(3, 11), time(19), LIMA)
    rules = availability.item_rules(conn, user, item_id)
    with as_user(conn, user):
        assert follow_up_store.calendar_in(conn, user, LATER).is_allowed(rules, during, urgent=False)

    reply(data_of(listed()[1], NEW), "del 10 al 15 de marzo")

    with as_user(conn, user):
        assert not follow_up_store.calendar_in(conn, user, LATER).is_allowed(rules, during, urgent=False)
