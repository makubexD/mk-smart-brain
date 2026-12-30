"""`/ajustes`: the list, a setting's screen and what its buttons store."""

import uuid
from zoneinfo import ZoneInfo

import psycopg
import pytest

from brain import callbacks, prompts, screen_text, settings, words
from test_answers import chat, prompts_of  # noqa: F401  fixture
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_messages import FRIDAY, LIMA, NOW, admin, at, conn, create, no_holidays, user  # noqa: F401  fixtures
from test_screens import GONE, Send, data_of, edited, handlers, send, tap  # noqa: F401  fixtures
from test_view_answers import keyboards, texts_of

CHANGE, RESET, BACK = "Cambiar", "Volver al predeterminado", "‹ Volver"
OTHER, ZONE_QUESTION = "Otra…", prompts.hinted("¿En qué ciudad estás? (o «Europe/Paris»)")


def number_of(key: str) -> str:
    """The zone is number 1."""
    return str(screen_text.SETTING_KEYS.index(key) + 2)


def stored(admin: psycopg.Connection, user_id: uuid.UUID) -> list[tuple[str, object]]:
    return admin.execute("SELECT key, value FROM user_setting WHERE user_id = %s ORDER BY key", [user_id]).fetchall()


@pytest.fixture
def opened(send, tap):
    """The screen of a setting, reached by its number in `/ajustes`."""

    def opened(key):
        _, keyboard = send("/ajustes")
        return edited(tap(data_of(keyboard, number_of(key))))

    return opened


def test_the_list_numbers_the_zone_and_every_setting(send: Send) -> None:
    text, keyboard = send("/ajustes")

    lines = text.split("\n")
    assert lines[:3] == ["Ajustes", "1. Zona horaria: America/Lima", "2. Elementos por página: 8"]
    assert lines[-2:] == ["19. Silencio tras guardar (minutos): 60", "20. Largo del título en listas: 40"]
    assert len(lines) == 21
    assert [[button["text"] for button in row] for row in keyboard] == [
        ["1", "2", "3", "4", "5"], ["6", "7", "8", "9", "10"], ["11", "12", "13", "14", "15"],
        ["16", "17", "18", "19", "20"],
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("key", "lowest", "highest"), [("quiet_after_save_minutes", 1, 10080), ("list_title_chars", 10, 100)]
)
def test_the_bounds_of_a_new_setting(key, lowest, highest) -> None:
    setting = next(each for each in settings.registry.settings() if each.key == key)

    values = (lowest - 1, lowest, highest, highest + 1)

    assert [setting.validate(value) for value in values] == [False, True, True, False]


def test_a_yes_or_no_setting_stores_what_its_button_says(opened, tap, admin, user) -> None:
    text, keyboard = opened("morning_check")
    assert text == "Repaso de la mañana\nAhora: sí\nPredeterminado: sí"
    assert [[button["text"] for button in row] for row in keyboard] == [["Sí", "No"], [RESET], [BACK]]

    for _ in range(2):
        text, _keyboard = edited(tap(data_of(keyboard, "No")))

        assert "Ahora: no" in text
        assert stored(admin, user) == [("morning_check", False)]


def test_a_reset_removes_what_was_stored(opened, tap, conn, admin, user) -> None:
    settings.registry.set_value(conn, user, "snooze_limit", 5, NOW)
    text, keyboard = opened("snooze_limit")
    default = next(each.default for each in settings.registry.settings() if each.key == "snooze_limit")
    assert "Ahora: 5" in text
    assert [[button["text"] for button in row] for row in keyboard] == [[CHANGE, RESET], [BACK]]

    text, _ = edited(tap(data_of(keyboard, RESET)))

    assert f"Ahora: {default}\nPredeterminado: {default}" in text
    assert stored(admin, user) == []


def test_lunch_as_personal_time_moves_the_reminder_into_lunch(opened, tap, conn, admin, user) -> None:
    item_id = create(conn, user, on=FRIDAY)
    query = "SELECT next_fire_at FROM follow_up WHERE item_id = %s"
    [(before,)] = admin.execute(query, [item_id]).fetchall()

    _, keyboard = opened("lunch_is_personal")
    edited(tap(data_of(keyboard, "Sí")))

    [(after,)] = admin.execute(query, [item_id]).fetchall()
    assert (after, after < before) == (at(13, day=FRIDAY), True)


def test_the_zone_offers_its_cities_and_no_reset(send, tap) -> None:
    _, keyboard = send("/ajustes")

    text, keyboard = edited(tap(data_of(keyboard, "1")))

    assert text == "Zona horaria\nAhora: America/Lima"
    labels = [[button["text"] for button in row] for row in keyboard]
    assert labels[0] == ["Lima", "Bogotá", "Quito"] and labels[-2:] == [[OTHER], [BACK]]
    # One button for each zone, named by its first city.
    cities = [label for row in labels[:-2] for label in row]
    assert len(cities) == len(set(words.load()["about"]["cities"].values())) and "Cusco" not in cities


def test_back_draws_the_list_again(send, opened, tap) -> None:
    listed = send("/ajustes")
    _, keyboard = opened("snooze_limit")

    assert edited(tap(data_of(keyboard, BACK))) == listed


@pytest.mark.parametrize(
    "parts",
    [
        (callbacks.OPEN_SETTING, "nothing"),
        (callbacks.RESET_SETTING, "nothing"),
        (callbacks.SET_SETTING, "nothing", "1"),
        (callbacks.SET_SETTING, "snooze_limit", "1"),
        (callbacks.SET_SETTING, "morning_check", "2"),
        (callbacks.SET_SETTING, "morning_check"),
        ("?",),
        (),
    ],
    ids=["open unknown", "reset unknown", "set unknown", "yes for a number", "not a choice", "no value",
         "unknown action", "no action"],
)  # fmt: skip
def test_a_tap_that_names_nothing_writes_nothing(tap, admin, user, parts) -> None:
    out = tap(callbacks.pack(callbacks.SETTINGS, *parts))

    assert (out.toast, out.calls, stored(admin, user)) == (GONE, (), [])


def question_of(chat, admin, user, key: str) -> str:
    """Tap «Cambiar» of a setting; the id of the question it sends."""
    chat.tap(callbacks.pack(callbacks.SETTINGS, callbacks.ASK_SETTING, key))
    [said] = texts_of(chat)
    assert said.startswith("¿Nuevo valor de «")
    return prompts_of(admin, user)[-1][0]


def test_a_typed_page_size_is_stored_and_pages_the_lists(chat, conn, admin, user) -> None:
    for number in range(6):
        create(conn, user, f"Item {number}")

    chat.write("5", to=question_of(chat, admin, user, "list_page_size"))

    [said] = texts_of(chat)
    assert "Ahora: 5" in said
    [keyboard] = keyboards(chat)
    assert [[button["text"] for button in row] for row in keyboard] == [[CHANGE, RESET], [BACK]]
    assert stored(admin, user) == [("list_page_size", 5)]
    chat.write("/pendientes")
    assert texts_of(chat)[0].startswith("Pendientes (1 de 2)")


@pytest.mark.parametrize("bad", ["0", "21", "abc", "3.5"])
def test_a_value_out_of_range_is_asked_again(chat, admin, user, bad) -> None:
    chat.write(bad, to=question_of(chat, admin, user, "list_page_size"))

    assert texts_of(chat) == [prompts.hinted("No entendí. ¿Nuevo valor de «Elementos por página»?")]
    assert stored(admin, user) == []

    chat.write("4", to=prompts_of(admin, user)[-1][0])

    assert stored(admin, user) == [("list_page_size", 4)]


def test_a_currency_is_upper_cased(chat, admin, user) -> None:
    chat.write("soles", to=question_of(chat, admin, user, "default_currency"))

    assert texts_of(chat) == [prompts.hinted("No entendí. ¿Nuevo valor de «Moneda»?")]

    chat.write("usd", to=prompts_of(admin, user)[-1][0])

    assert stored(admin, user) == [("default_currency", "USD")]


def test_a_country_code_stays_text(chat, admin, user) -> None:
    chat.write("57", to=question_of(chat, admin, user, "default_country_code"))

    assert stored(admin, user) == [("default_country_code", "57")]


def test_the_same_answer_twice_writes_once_and_shows_the_screen_again(chat, admin, user) -> None:
    chat.write("5", to=question_of(chat, admin, user, "list_page_size"))
    [said] = texts_of(chat)
    admin.execute("DELETE FROM user_setting WHERE user_id = %s", [user])

    chat.again()

    [again] = texts_of(chat)
    assert again.startswith("Elementos por página")
    assert stored(admin, user) == []
    assert said.startswith("Elementos por página")


@pytest.mark.parametrize("key", ["nothing", "morning_check"])
def test_asking_for_what_is_not_typed_is_gone(tap, admin, user, key) -> None:
    out = tap(callbacks.pack(callbacks.SETTINGS, callbacks.ASK_SETTING, key))

    assert (out.toast, out.asks, stored(admin, user)) == (GONE, (), [])


def zone_of(admin: psycopg.Connection, user_id: uuid.UUID) -> str:
    [(name,)] = admin.execute("SELECT timezone FROM app_user WHERE id = %s", [user_id]).fetchall()
    return name


@pytest.fixture
def zone_keyboard(send, tap):
    _, keyboard = send("/ajustes")
    return edited(tap(data_of(keyboard, "1")))[1]


def test_a_city_sets_the_zone_and_keeps_the_hour(zone_keyboard, tap, conn, admin, user) -> None:
    item_id = create(conn, user, on=FRIDAY)
    query = "SELECT next_fire_at FROM follow_up WHERE item_id = %s"
    [(before,)] = admin.execute(query, [item_id]).fetchall()

    text, _ = edited(tap(data_of(zone_keyboard, "Madrid")))

    [(after,)] = admin.execute(query, [item_id]).fetchall()
    assert text == "Zona horaria\nAhora: Europe/Madrid"
    assert zone_of(admin, user) == "Europe/Madrid"
    assert after.astimezone(ZoneInfo("Europe/Madrid")).time() == before.astimezone(LIMA).time()


@pytest.mark.parametrize(
    "parts", [("0", "Madrid"), ("999", "Lima"), ("x", "Lima"), ("0",), ("٣", "Lima")],
    ids=["another city there", "past the table", "no number", "no city", "not an ASCII digit"],
)  # fmt: skip
def test_a_button_of_a_changed_table_is_gone(tap, admin, user, parts) -> None:
    out = tap(callbacks.pack(callbacks.SETTINGS, callbacks.SET_ZONE, *parts))

    assert (out.toast, out.calls, zone_of(admin, user)) == (GONE, (), "America/Lima")


def zone_question(chat, admin, user) -> str:
    chat.tap(callbacks.pack(callbacks.SETTINGS, callbacks.ASK_ZONE))
    assert texts_of(chat) == [ZONE_QUESTION]
    return prompts_of(admin, user)[-1][0]


@pytest.mark.parametrize(
    ("answer", "zone"),
    [("bogota", "America/Bogota"), ("  ciudad  de mexico ", "America/Mexico_City"), ("Europe/Paris", "Europe/Paris")],
)
def test_a_typed_city_or_zone_name_is_stored(chat, admin, user, answer, zone) -> None:
    chat.write(answer, to=zone_question(chat, admin, user))

    assert texts_of(chat) == [f"Zona horaria\nAhora: {zone}"]
    assert zone_of(admin, user) == zone

    chat.again()

    assert texts_of(chat) == [f"Zona horaria\nAhora: {zone}"]


@pytest.mark.parametrize("answer", ["CET", "localtime", "Narnia"])
def test_what_is_no_zone_is_asked_again(chat, admin, user, answer) -> None:
    chat.write(answer, to=zone_question(chat, admin, user))

    assert texts_of(chat) == [f"No entendí. {ZONE_QUESTION}"]
    assert zone_of(admin, user) == "America/Lima"
