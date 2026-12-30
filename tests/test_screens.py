"""`/hoy` and `/pendientes`, and the buttons that move through their pages."""

import uuid
from collections.abc import Callable
from datetime import timedelta

import pytest

from brain import bot, callbacks, follow_up, items, ledger, lists, settings, states
from brain.clock import FixedClock
from brain.db.session import as_user
from brain.screens import PAGE_SIZE_KEY
from seed import SEEDS
from test_messages import LATER, NOW, admin, conn, create, no_holidays, user  # noqa: F401  fixtures

CHAT, MESSAGE_ID = 5, 77
# What the `send` fixture gives: a command's text and keyboard.
Send = Callable[[str], tuple[str, list]]
FILTERS = ["Categoría", "Proyecto", "Persona"]
GONE = "Eso ya no aplica"


@pytest.fixture
def handlers():
    return bot.ChatHandlers(FixedClock(LATER), {})


@pytest.fixture
def send(handlers, conn, user):
    """What a typed command sends: its text and keyboard."""

    def send(text):
        out = handlers.message(conn, user, {"chat": {"id": CHAT}, "text": text})
        [call] = out.calls
        assert (call.method, call.params["chat_id"]) == ("sendMessage", CHAT)
        return call.params["text"], call.params.get("reply_markup", {}).get("inline_keyboard", [])

    return send


@pytest.fixture
def tap(handlers, conn, user):
    def tap(data):
        message = {"message_id": MESSAGE_ID, "chat": {"id": CHAT}}
        return handlers.tap(conn, user, {"data": data, "message": message})

    return tap


@pytest.fixture
def other(admin):
    """Another user."""
    user_id = uuid.uuid4()
    SEEDS["app_user"](admin, user_id)
    return user_id


def edited(out):
    [call] = out.calls
    assert call.method == "editMessageText"
    assert (call.params["chat_id"], call.params["message_id"], out.toast) == (CHAT, MESSAGE_ID, None)
    return call.params["text"], call.params["reply_markup"]["inline_keyboard"]


def data_of(keyboard, label):
    [found] = [button["callback_data"] for row in keyboard for button in row if button["text"] == label]
    return found


def page_size(conn, user_id, size):
    settings.registry.set_value(conn, user_id, PAGE_SIZE_KEY, size, NOW)


def today_item(conn, user_id, title, at=NOW):
    day = LATER.date()
    return items.create(conn, user_id, at, title, dates={"on": items.Day(day, day)}).item_id


def two_today_items(conn, user_id):
    """«Uno» then «Dos»: the list orders items of one day by when they were written."""
    today_item(conn, user_id, "Uno")
    today_item(conn, user_id, "Dos", at=NOW + timedelta(minutes=1))


def labels(keyboard):
    return [button["text"] for row in keyboard for button in row]


def test_an_empty_today_says_so_with_no_buttons(send):
    assert send("/hoy") == ("Hoy\n\nNada para hoy", [])


def test_an_empty_pending_list_still_offers_the_filters(send):
    text, keyboard = send("/pendientes")

    assert (text, labels(keyboard)) == ("Pendientes\n\nNo hay nada pendiente", FILTERS)


@pytest.mark.parametrize("command", ["/hoy", "/hoy@invented_bot", "/hoy ahora"])
def test_hoy_lists_the_items_of_the_day(send, conn, user, command):
    today_item(conn, user, "Foco")
    create(conn, user, "Más adelante", on=LATER.date().replace(year=LATER.year + 1))

    text, _ = send(command)

    assert text.startswith("Hoy\n\n1. lun 2 mar · Foco")
    assert "Más adelante" not in text


def test_two_pages_and_back(send, tap, conn, user):
    page_size(conn, user, 1)
    two_today_items(conn, user)

    first, keyboard = send("/pendientes")
    second, keyboard_of_second = edited(tap(data_of(keyboard, "Siguiente ›")))

    assert first.startswith("Pendientes (1 de 2)\n\n1. lun 2 mar · Uno")
    assert second.startswith("Pendientes (2 de 2)\n\n1. lun 2 mar · Dos")
    assert edited(tap(data_of(keyboard_of_second, "‹ Anterior"))) == (first, keyboard)


def test_the_pages_of_hoy(send, tap, conn, user):
    page_size(conn, user, 1)
    two_today_items(conn, user)

    _, keyboard = send("/hoy")
    second, _ = edited(tap(data_of(keyboard, "Siguiente ›")))

    assert second.startswith("Hoy (2 de 2)\n\n1. lun 2 mar · Dos")


def test_a_page_past_the_end_of_a_shrunk_list_is_the_last(tap, conn, user):
    page_size(conn, user, 1)
    today_item(conn, user, "Uno")

    text, keyboard = edited(tap(callbacks.pack(callbacks.LIST, callbacks.PENDING_LIST, "", "", 2)))

    assert text.startswith("Pendientes\n\n1. lun 2 mar · Uno")
    assert labels(keyboard) == ["1", *FILTERS]


def test_an_edit_with_no_buttons_carries_an_empty_keyboard(tap):
    text, keyboard = edited(tap(callbacks.pack(callbacks.LIST, callbacks.TODAY_LIST, "", "", 2)))

    assert (text, keyboard) == ("Hoy\n\nNada para hoy", [])


@pytest.mark.parametrize(
    "parts",
    [
        ("p", "", ""),  # a part short
        ("p", "", "", "1", "1"),  # a part too many
        ("z", "", "", "1"),  # no such list
        ("d", "c", "AAAAAAAAAAAAAAAAAAAAAA", "1"),  # «Hechos» takes no filter
        ("p", "z", "AAAAAAAAAAAAAAAAAAAAAA", "1"),  # no such filter
        ("p", "c", "", "1"),  # a filter with no id
        ("p", "", "AAAAAAAAAAAAAAAAAAAAAA", "1"),  # an id with no filter
        ("p", "c", "short", "1"),
        ("t", "c", "AAAAAAAAAAAAAAAAAAAAAA", "1"),  # «Hoy» takes no filter
        ("p", "", "", "0"),
        ("p", "", "", "-1"),
        ("p", "", "", "x"),
    ],
)
def test_a_tap_with_a_bad_part_is_gone(tap, parts):
    out = tap(":".join((callbacks.LIST, *parts)))

    assert (out.calls, out.toast) == ((), GONE)


def test_a_filtered_list_has_the_name_and_only_its_items(tap, conn, user):
    category_id = lists.add(conn, user, "category", "Inventada")
    create(conn, user, "Dentro", category_id=category_id)
    create(conn, user, "Fuera")

    text, _ = edited(tap(callbacks.pack(callbacks.LIST, "p", callbacks.BY_CATEGORY, category_id, 1)))

    assert text.startswith("Pendientes · Inventada\n\n1. vie 6 mar · Dentro")
    assert "Fuera" not in text


@pytest.mark.parametrize(
    ("by", "noun"),
    [(callbacks.BY_CATEGORY, "category"), (callbacks.BY_PROJECT, "project"), (callbacks.BY_PERSON, "person")],
)
def test_another_users_filter_shows_an_empty_list(tap, conn, user, other, by, noun):
    theirs = lists.add(conn, other, noun, "Ajena")
    today_item(conn, user, "Mía")

    out = tap(callbacks.pack(callbacks.LIST, "p", by, theirs, 1))

    text, keyboard = edited(out)
    assert (text, labels(keyboard)) == ("Pendientes\n\nNo hay nada pendiente", [*FILTERS, "Todo"])


def test_an_item_of_another_user_is_not_listed(send, conn, other):
    create(conn, other, "Ajeno", on=LATER.date())

    assert send("/pendientes")[0] == "Pendientes\n\nNo hay nada pendiente"


@pytest.mark.parametrize("command", ["/x", "/", "/ayuda"])
def test_an_unknown_command_shows_the_help(send, command):
    text, _ = send(command)

    assert text.startswith("Escribe lo que quieras recordar")


def test_nothing_is_left_open_in_the_transaction(send, conn, user):
    send("/hoy")

    with as_user(conn, user):
        assert conn.execute("SELECT 1").fetchone() == (1,)


KINDS = [("Categoría", "category"), ("Proyecto", "project"), ("Persona", "person")]


def linked_item(conn, user_id, noun, entry_id, title):
    links = {"people": [(entry_id, "with")]} if noun == "person" else {f"{noun}_id": entry_id}
    return create(conn, user_id, title, **links)


@pytest.mark.parametrize(("label", "noun"), KINDS)
def test_each_kind_filters_and_todo_returns_to_the_whole_list(send, tap, conn, user, label, noun):
    entry_id = lists.add(conn, user, noun, "Inventada")
    linked_item(conn, user, noun, entry_id, "Dentro")
    create(conn, user, "Fuera")
    whole, keyboard = send("/pendientes")

    choice, buttons = edited(tap(data_of(keyboard, label)))
    filtered, keyboard_of_filtered = edited(tap(data_of(buttons, "Inventada")))

    assert choice == label
    assert filtered.startswith("Pendientes · Inventada\n\n1. vie 6 mar · Dentro")
    assert "Fuera" not in filtered
    assert labels(keyboard_of_filtered) == ["1", *FILTERS, "Todo"]
    assert edited(tap(data_of(keyboard_of_filtered, "Todo"))) == (whole, keyboard)


@pytest.mark.parametrize(("label", "noun"), KINDS)
def test_a_kind_with_no_entries_says_so(send, tap, label, noun):
    _, keyboard = send("/pendientes")

    text, buttons = edited(tap(data_of(keyboard, label)))

    # A new user has no category, project or person in these tests.
    assert (text, labels(buttons)) == (f"{label}\n\nTodavía no hay ninguno", ["‹ Volver"])
    assert edited(tap(data_of(buttons, "‹ Volver")))[0].startswith("Pendientes")


def test_more_entries_than_a_page(tap, conn, user):
    page_size(conn, user, 1)
    for name in ("Alfa", "Beta"):
        lists.add(conn, user, "project", name)

    first, buttons = edited(tap(callbacks.pack(callbacks.FILTERS, callbacks.BY_PROJECT, 1)))
    second, buttons_of_second = edited(tap(data_of(buttons, "Siguiente ›")))

    assert (first, labels(buttons)) == ("Proyecto (1 de 2)", ["Alfa", "Siguiente ›", "‹ Volver"])
    assert (second, labels(buttons_of_second)) == ("Proyecto (2 de 2)", ["Beta", "‹ Anterior", "‹ Volver"])


def test_an_archived_entry_is_not_offered(tap, conn, user):
    project_id = lists.add(conn, user, "project", "Vieja")
    lists.archive(conn, user, "project", project_id, NOW)

    text, _ = edited(tap(callbacks.pack(callbacks.FILTERS, callbacks.BY_PROJECT, 1)))

    assert text == "Proyecto\n\nTodavía no hay ninguno"


def test_a_long_name_is_cut_in_its_button(tap, conn, user):
    lists.add(conn, user, "project", "x" * 200)

    _, buttons = edited(tap(callbacks.pack(callbacks.FILTERS, callbacks.BY_PROJECT, 1)))

    assert labels(buttons)[0] == "x" * 99 + "…"


def test_a_removed_category_in_an_old_button_is_an_empty_list(tap, conn, user):
    category_id = lists.add(conn, user, "category", "Quitada")
    create(conn, user, "Suelta", category_id=category_id)
    lists.remove_category(conn, user, category_id)

    text, _ = edited(tap(callbacks.pack(callbacks.LIST, "p", callbacks.BY_CATEGORY, category_id, 1)))

    assert text == "Pendientes\n\nNo hay nada pendiente"


@pytest.mark.parametrize("parts", [("c",), ("c", "1", "1"), ("z", "1"), ("", "1"), ("c", "0"), ("c", "x")])
def test_a_bad_filter_tap_is_gone(tap, parts):
    out = tap(":".join((callbacks.FILTERS, *parts)))

    assert (out.calls, out.toast) == ((), GONE)


def done_item(conn, user_id, title, at=LATER):
    item_id = create(conn, user_id, title)
    states.done(conn, user_id, item_id, f"test:done:{item_id}", at)
    return item_id


def dropped_item(conn, user_id, title, at=LATER):
    item_id = create(conn, user_id, title)
    states.drop(conn, user_id, item_id, at)
    return item_id


def state_of(admin, item_id):
    return admin.execute("SELECT state FROM item WHERE id = %s", [item_id]).fetchone()[0]


def open_from_hechos(send, tap):
    _, keyboard = send("/hechos")
    return edited(tap(data_of(keyboard, "1")))


def test_an_empty_hechos(send):
    assert send("/hechos") == ("Hechos\n\nTodavía no hay nada hecho", [])


def test_two_pages_of_hechos_latest_first(send, tap, conn, user):
    page_size(conn, user, 1)
    done_item(conn, user, "Antes")
    dropped_item(conn, user, "Después", at=LATER + timedelta(minutes=1))
    create(conn, user, "Abierto")

    first, keyboard = send("/hechos")
    second, _ = edited(tap(data_of(keyboard, "Siguiente ›")))

    assert first.startswith("Hechos (1 de 2)\n\n1. ✗ lun 2 mar · Después")
    assert second.startswith("Hechos (2 de 2)\n\n1. ✓ lun 2 mar · Antes")


@pytest.mark.parametrize(
    ("make", "line"), [(done_item, "✓ Hecho el "), (dropped_item, "✗ Dejado el ")], ids=["done", "dropped"]
)
def test_a_closed_item_is_undone_from_its_view(send, tap, conn, admin, user, make, line):
    item_id = make(conn, user, "Foco")
    text, keyboard = open_from_hechos(send, tap)

    _, after = edited(tap(data_of(keyboard, "Deshacer")))

    assert line in text
    assert labels(keyboard) == ["Deshacer", "‹ Volver"]
    drawn = ["✓ Hecho", "Posponer", "Dejar", "Editar", "Fecha", "Avisos", "Dinero", "‹ Volver"]
    assert (labels(after), state_of(admin, item_id)) == (drawn, "open")


def test_a_second_tap_on_a_done_changes_nothing(send, tap, conn, admin, user):
    item_id = done_item(conn, user, "Foco")
    _, keyboard = open_from_hechos(send, tap)
    tap(data_of(keyboard, "Deshacer"))
    updated = admin.execute("SELECT updated_at FROM item WHERE id = %s", [item_id]).fetchone()

    _, after = edited(tap(data_of(keyboard, "Deshacer")))

    assert labels(after) == ["✓ Hecho", "Posponer", "Dejar", "Editar", "Fecha", "Avisos", "Dinero", "‹ Volver"]
    assert admin.execute("SELECT updated_at FROM item WHERE id = %s", [item_id]).fetchone() == updated


def test_a_second_tap_on_a_drop_is_gone(send, tap, conn, user):
    dropped_item(conn, user, "Foco")
    _, keyboard = open_from_hechos(send, tap)
    tap(data_of(keyboard, "Deshacer"))

    assert tap(data_of(keyboard, "Deshacer")).toast == GONE


def test_an_undo_the_ledger_refuses_says_who_holds_the_money(send, tap, conn, admin, user):
    person_id = lists.add(conn, user, "person", "Ana")

    def held(title):
        item_id = create(conn, user, title, people=[(person_id, "counterparty")])
        ledger.set_money(conn, user, item_id, NOW, "held", "PEN")
        return item_id

    first = held("Uno")
    ledger.done(conn, user, first, f"test:done:{first}", LATER)
    held("Dos")
    _, keyboard = open_from_hechos(send, tap)

    out = tap(data_of(keyboard, "Deshacer"))

    [said] = [call for call in out.calls if call.method == "sendMessage"]
    assert said.params["text"] == "Ya guardas dinero de Ana en «Dos»"
    assert (out.toast, state_of(admin, first)) == (None, "done")


def test_a_repeating_item_is_not_in_hechos_while_open(send, conn, user):
    item_id = today_item(conn, user, "Foco")
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "week")
    states.done(conn, user, item_id, "test:done:repeat", LATER)

    assert send("/hechos")[0] == "Hechos\n\nTodavía no hay nada hecho"


@pytest.mark.parametrize("command", ["/hoy", "/pendientes"])
def test_held_money_is_on_neither_list(send, conn, user, command):
    item_id = today_item(conn, user, "Ana: 500 soles")
    ledger.set_money(conn, user, item_id, NOW, "held", "PEN")

    text, keyboard = send(command)

    assert "Ana" not in text
    assert "1" not in labels(keyboard)
