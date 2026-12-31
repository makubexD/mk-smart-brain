"""A list's text and keyboard (plan-r1-telegram-screens.md, «Screens»)."""

import uuid
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from brain import callbacks, items, screen_text, screens, settings, views
from brain.callbacks import pack
from brain.layout import fits

LIMA = ZoneInfo("America/Lima")
TODAY = date(2026, 1, 14)
AT = datetime(2026, 1, 14, 3, 0, tzinfo=UTC)  # still the 13th in Lima
CATEGORY = uuid.UUID(int=99)
FILTER_ROW = ["Categoría", "Proyecto", "Persona"]


def item(number, title="Arreglar el foco", *, state="open", dates=None, locked=False, overdue=False, closed_at=None):
    return views.Item(
        id=uuid.UUID(int=number), title=title, note=None, state=state, closed_at=closed_at, category_id=None,
        project_id=None, is_private=locked, urgent=False, proof="none", also_called=[], source_text="",
        created_at=AT, updated_at=AT, dates=dates or {}, people=[], overdue=overdue,
    )  # fmt: skip


ONE_PAGE = screen_text.Page(1, 1, 0)


def show(rows, kind=callbacks.PENDING_LIST, page=ONE_PAGE, filtered=None, title_chars=40):
    return screen_text.list_screen(kind, rows, page, zone=LIMA, today=TODAY, title_chars=title_chars, filtered=filtered)


def day(month, number, last=None):
    first = date(2026, month, number)
    return items.Day(first, last or first)


@pytest.mark.parametrize(
    "requested, count, page",
    [
        (1, 0, (1, 1, 0)),
        (1, 1, (1, 1, 0)),
        (1, 8, (1, 1, 0)),
        (1, 9, (1, 2, 0)),
        (2, 9, (2, 2, 8)),
        (7, 9, (2, 2, 8)),
        (3, 0, (1, 1, 0)),
    ],
)
def test_the_page_asked_for(requested, count, page):
    assert screen_text.page_of(requested, count, 8) == screen_text.Page(*page)


@pytest.mark.parametrize(
    "kind, text",
    [
        (callbacks.TODAY_LIST, "Hoy\n\nNada para hoy"),
        (callbacks.PENDING_LIST, "Pendientes\n\nNo hay nada pendiente"),
        (callbacks.DONE_LIST, "Hechos\n\nTodavía no hay nada hecho"),
    ],
)
def test_an_empty_list(kind, text):
    shown, keyboard = show([], kind)

    filters = [FILTER_ROW] if kind == callbacks.PENDING_LIST else []
    assert (shown, [[button["text"] for button in row] for row in keyboard]) == (text, filters)


def test_the_rows_of_an_open_list():
    rows = [
        item(1, "Pagar la luz", dates={"due": day(1, 15), "start": day(1, 1)}, overdue=True),
        item(2),
        item(3, "Comprar el regalo", dates={"on": day(1, 16)}, locked=True),
        item(4, "Viajar", dates={"start": day(3, 28, date(2026, 4, 2))}),
        item(5, "Llamar", dates={"due": items.At(datetime(2027, 1, 2, 3, tzinfo=UTC))}),
    ]

    text, keyboard = show(rows)

    assert text == (
        "Pendientes\n\n"
        "1. ⚠️ jue 15 ene · Pagar la luz\n"
        "2. Arreglar el foco\n"
        "3. 🔒 vie 16 ene · Comprar el regalo\n"
        "4. sáb 28 mar al jue 2 abr · Viajar\n"
        "5. vie 1 ene 2027 · Llamar"
    )
    assert [button["text"] for button in keyboard[0]] == ["1", "2", "3", "4", "5"]
    assert keyboard[0][0]["callback_data"] == pack(callbacks.VIEW, rows[0].id, "p", "", "", 1)
    assert len(keyboard) == 2
    assert [button["callback_data"] for button in keyboard[1]] == ["lf:c:1", "lf:j:1", "lf:p:1"]


def test_the_rows_of_the_closed_list():
    rows = [
        item(1, "Comprar flores", state="done", closed_at=AT, dates={"due": day(1, 1)}),
        item(2, "Llamar al banco", state="dropped", closed_at=datetime(2026, 1, 13, 17, tzinfo=UTC), locked=True),
    ]

    text, _ = show(rows, callbacks.DONE_LIST)

    assert text == "Hechos\n\n1. ✓ mar 13 ene · Comprar flores\n2. ✗ 🔒 mar 13 ene · Llamar al banco"


GROUPED = [
    item(1, "Uno", dates={"due": day(1, 10)}, locked=True, overdue=True),
    item(2, "Dos", dates={"on": day(1, 14)}),
    item(3, "Tres"),
    item(4, "Cuatro", dates={"due": day(1, 16)}),
]


@pytest.mark.parametrize(
    "rows, page, text",
    [
        (
            GROUPED,
            ONE_PAGE,
            "Hoy\n\nVencido\n1. 🔒 sáb 10 ene · Uno\n\nHoy\n2. Dos\n\nTambién\n3. Tres\n4. vie 16 ene · Cuatro",
        ),
        ([item(1, "Dos", dates={"on": day(1, 14)})], ONE_PAGE, "Hoy\n\n1. Dos"),
        (GROUPED[:1], screen_text.Page(2, 2, 8), "Hoy (2 de 2)\n\nVencido\n1. 🔒 sáb 10 ene · Uno"),
        (GROUPED[1:3], ONE_PAGE, "Hoy\n\n1. Dos\n\nTambién\n2. Tres"),
        (GROUPED[1:2], screen_text.Page(2, 2, 8), "Hoy (2 de 2)\n\n1. Dos"),
        ([], ONE_PAGE, "Hoy\n\nNada para hoy"),
    ],
    ids=["three groups", "only today", "a second page", "today then other", "a page starting in today", "no rows"],
)
def test_hoy_shows_its_groups(rows, page, text):
    assert show(rows, callbacks.TODAY_LIST, page)[0] == text


def test_an_overdue_row_keeps_its_mark_on_pendientes():
    assert show(GROUPED[:1])[0] == "Pendientes\n\n1. ⚠️ 🔒 sáb 10 ene · Uno"


@pytest.mark.parametrize(
    "number, offset, moves",
    [(1, 0, ["Siguiente ›"]), (2, 8, ["‹ Anterior", "Siguiente ›"]), (3, 16, ["‹ Anterior"])],
)
def test_more_than_one_page(number, offset, moves):
    text, keyboard = show([item(n) for n in range(7)], page=screen_text.Page(number, 3, offset))

    assert text.startswith(f"Pendientes ({number} de 3)\n\n1. ")
    assert [len(row) for row in keyboard] == [5, 2, len(moves), 3]
    assert [button["text"] for button in keyboard[-2]] == moves
    pages = {"Siguiente ›": number + 1, "‹ Anterior": number - 1}
    expected = [pack(callbacks.LIST, "p", "", "", pages[move]) for move in moves]
    assert [button["callback_data"] for button in keyboard[-2]] == expected


def test_a_filter_names_the_title_and_travels_in_every_button():
    filtered = screen_text.Filter(callbacks.BY_CATEGORY, CATEGORY, "Casa")

    text, keyboard = show([item(1)], page=screen_text.Page(1, 2, 0), filtered=filtered)

    assert text.startswith("Pendientes · Casa (1 de 2)\n")
    assert keyboard[0][0]["callback_data"] == pack(callbacks.VIEW, item(1).id, "p", "c", CATEGORY, 1)
    assert keyboard[1][0]["callback_data"] == pack(callbacks.LIST, "p", "c", CATEGORY, 2)


def test_a_filter_whose_entry_is_gone_leaves_the_plain_title():
    filtered = screen_text.Filter(callbacks.BY_CATEGORY, CATEGORY, None)

    assert show([], filtered=filtered)[0] == "Pendientes\n\nNo hay nada pendiente"


@pytest.mark.parametrize(
    "text, chars, result",
    [
        ("uno\n\n  dos\ttres", 40, "uno dos tres"),
        ("Llamar a la clínica para pedir la cita de febrero", 40, "Llamar a la clínica para pedir la cita…"),
        ("a" * 40, 40, "a" * 40),
        ("a" * 41, 40, "a" * 39 + "…"),
        ("comprar pan, leche y huevos", 13, "comprar pan…"),
        ("uno dos tres", 8, "uno dos…"),
        ("uno dos tres", 9, "uno dos…"),
    ],
)
def test_a_list_title_is_one_line_cut_at_a_whole_word(text, chars, result):
    shown, _ = show([item(1, text)], title_chars=chars)

    assert shown.split("\n")[2:] == [f"1. {result}"]


def test_long_titles_are_cut_shorter_until_the_list_fits():
    rows = [item(n, "😀" * 500) for n in range(1, 21)]

    text, keyboard = show(rows, title_chars=1000)

    assert fits(text)
    lines = text.split("\n")[2:]
    assert [line.split(".")[0] for line in lines] == [str(n) for n in range(1, 21)]
    assert [button["text"] for row in keyboard for button in row] == [*(str(n) for n in range(1, 21)), *FILTER_ROW]
    assert all(line.endswith("…") for line in lines)


def test_the_page_size_is_a_setting_from_1_to_20():
    setting = next(each for each in settings.registry.settings() if each.key == screens.PAGE_SIZE_KEY)

    assert (setting.module, setting.default) == ("telegram", 8)
    assert [setting.validate(size) for size in (0, 1, 20, 21)] == [False, True, True, False]
