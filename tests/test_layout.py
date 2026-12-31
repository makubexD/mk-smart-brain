import uuid
from dataclasses import replace
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from brain import callbacks, layout
from brain.callbacks import pack
from brain.channel import Line, Link, Message
from brain.layout import Facts

LIMA = ZoneInfo("America/Lima")
ITEM = uuid.UUID(int=1)
OTHER = uuid.UUID(int=2)
OUTBOX = uuid.UUID(int=3)
COMPLETION = uuid.UUID(int=4)
FACTS = Facts(
    count=2,
    revision=5,
    day=739000,
    repeats=False,
    bill=False,
    turn_anchor=None,
    completion_id=COMPLETION,
    closing=None,
    ticked=False,
)
WHATSAPP = Link("whatsapp", "https://wa.me/51999999999?text=Hola")
TELEGRAM = Link("telegram", "https://t.me/invented_name?text=Hola")


def line(
    item_id=ITEM, title="Arreglar el foco", state="live", kind="reminder", late_since=None, count=1, owed=(), links=()
):
    return Line(item_id, OUTBOX, kind, title, state, late_since, count, owed, links)


def render(*lines, kind="reminder", snooze_all=False, facts=FACTS, tick_counts=None, check_days=None):
    by_item = {each.item_id: facts for each in lines}
    message = Message(kind, tuple(lines), snooze_all)
    counts = tick_counts or {each.item_id: 7 for each in lines}
    return layout.render(message, by_item, counts, LIMA, check_days)


def button(text, code, *parts):
    return {"text": text, "callback_data": pack(code, *parts)}


def url(text, address):
    return {"text": text, "url": address}


def done(text="✓ Hecho"):
    return button(text, callbacks.DONE, ITEM, 2)


ONE_LIVE = [
    done(),
    button("1 hora", callbacks.SNOOZE, ITEM, "h", 5),
    button("Mañana", callbacks.SNOOZE, ITEM, "t", 5),
    button("Más", callbacks.MORE, ITEM),
]


def test_a_title_is_sent_as_it_is():
    text, _ = render(line(title="<b>*_"))

    assert text == "<b>*_"


def test_a_late_line_says_its_time_in_the_zone():
    late_since = datetime(2027, 1, 15, 14, 0, tzinfo=UTC)

    text, _ = render(line(late_since=late_since))

    assert text == "Arreglar el foco\n(atrasado: era para las 09:00)"


def test_a_late_line_of_several_firings_says_how_many():
    late_since = datetime(2027, 1, 15, 14, 0, tzinfo=UTC)

    text, _ = render(line(late_since=late_since, count=3))

    assert text == "Arreglar el foco\n(atrasado: era para las 09:00; se juntaron 3 avisos)"


def test_owed_dates_name_the_year_only_of_an_older_one():
    text, _ = render(line(owed=(date(2026, 12, 15), date(2027, 1, 15))))

    assert text == "Arreglar el foco\nDebes: mar 15 dic 2026, vie 15 ene"


@pytest.mark.parametrize(
    "state, words",
    [
        ("below", "↓ recordado más abajo"),
        ("done", "✓ Hecho"),
        ("dropped", "Dejado"),
        ("snoozed", "⏰ Pospuesto"),
        ("skipped", "Saltado"),
    ],
)
def test_a_line_says_its_state(state, words):
    text, _ = render(line(state=state))

    assert text == f"Arreglar el foco\n{words}"


@pytest.mark.parametrize(
    ("again_at", "words"),
    [
        (datetime(2027, 1, 15, 18, 0, tzinfo=LIMA), "⏰ Pospuesto · aviso vie 15 ene 18:00"),
        (datetime(2028, 1, 14, 9, 5, tzinfo=LIMA), "⏰ Pospuesto · aviso vie 14 ene 2028 09:05"),
    ],
)
def test_a_snoozed_line_says_when_it_comes_back(again_at, words):
    snoozed = replace(line(state="snoozed"), again_at=again_at, again_year=2027)

    text, _ = render(snoozed, line(OTHER, "Escribir a mamá"))

    assert text == f"1. Arreglar el foco\n{words}\n2. Escribir a mamá"


def test_an_ask_line_asks():
    text, _ = render(line(kind="ask"), kind="ask")

    assert text == "Arreglar el foco\nSigue pendiente, ¿qué hago?"


def test_a_turn_line_says_whose_turn():
    text, _ = render(line(kind="turn"), kind="turn")

    assert text == "Te toca: Arreglar el foco"


def test_lines_follow_one_another():
    text, _ = render(line(), line(OTHER, "Escribir a mamá"))

    assert text == "1. Arreglar el foco\n2. Escribir a mamá"


def test_one_live_line():
    _, keyboard = render(line())

    assert keyboard == [ONE_LIVE]


def test_one_live_bill_has_its_done():
    _, keyboard = render(line(), facts=replace(FACTS, repeats=True, bill=True))

    assert keyboard == [ONE_LIVE]


def test_several_live_lines_have_numbered_rows_and_snooze_all():
    text, keyboard = render(line(title="A"), line(OTHER, "B"), snooze_all=True)

    assert text == "1. A\n2. B"
    assert keyboard == [
        [done("✓ 1"), button("Más 1", callbacks.MORE, ITEM)],
        [button("✓ 2", callbacks.DONE, OTHER, 2), button("Más 2", callbacks.MORE, OTHER)],
        [button("Posponer todo", callbacks.SHOW_SNOOZE_ALL)],
    ]


def test_a_bill_among_several_has_its_done():
    _, keyboard = render(line(), line(OTHER, "Luz"), facts=replace(FACTS, repeats=True, bill=True))

    assert keyboard == [
        [done("✓ 1"), button("Más 1", callbacks.MORE, ITEM)],
        [button("✓ 2", callbacks.DONE, OTHER, 2), button("Más 2", callbacks.MORE, OTHER)],
    ]


def test_a_done_line_keeps_its_number_and_so_does_the_next():
    text, keyboard = render(line(title="A", state="done"), line(OTHER, "B"))

    assert text == "1. A\n✓ Hecho\n2. B"
    assert keyboard == [
        [button("Deshacer 1", callbacks.UNDO_DONE, ITEM, COMPLETION)],
        [button("✓ 2", callbacks.DONE, OTHER, 2), button("Más 2", callbacks.MORE, OTHER)],
    ]


def test_a_line_below_keeps_its_number():
    text, _ = render(line(title="A", state="below"), line(OTHER, "B"))

    assert text == "1. A\n↓ recordado más abajo\n2. B"


def test_the_late_note_of_a_numbered_line_has_no_number():
    late = datetime(2027, 1, 5, 14, 0, tzinfo=UTC)

    text, _ = render(line(title="A"), line(OTHER, "B", late_since=late))

    assert text == "1. A\n2. B\n(atrasado: era para las 09:00)"


def test_a_contact_link_among_several_has_the_number():
    _, keyboard = render(line(), line(OTHER, "B", links=(WHATSAPP,)))

    assert keyboard[2] == [url("Escribirle (WhatsApp) 2", WHATSAPP.url)]


def test_an_ask():
    _, keyboard = render(line(kind="ask"), kind="ask")

    assert keyboard == [
        [
            button("Mantener", callbacks.KEEP, ITEM, 5),
            button("Otra fecha", callbacks.ASK_NEW_DATE, ITEM, 5),
            button("Dejar", callbacks.DROP, ITEM),
        ]
    ]


def test_a_turn():
    facts = replace(FACTS, turn_anchor=date(2027, 1, 4))

    _, keyboard = render(line(kind="turn"), kind="turn", facts=facts)

    swap = button("Cambiar turno", callbacks.SWAP_TURN, ITEM, date(2027, 1, 4).toordinal())
    assert keyboard == [[done(), swap]]


def test_a_turn_among_several_is_numbered():
    facts = replace(FACTS, turn_anchor=date(2027, 1, 4))

    text, keyboard = render(line(title="A"), line(OTHER, "B", kind="turn"), facts=facts)

    assert text == "1. A\n2. Te toca: B"
    swap = button("Cambiar turno 2", callbacks.SWAP_TURN, OTHER, date(2027, 1, 4).toordinal())
    assert keyboard[1] == [button("✓ 2", callbacks.DONE, OTHER, 2), swap]


@pytest.mark.parametrize(
    "state, expected",
    [
        ("done", [button("Deshacer", callbacks.UNDO_DONE, ITEM, COMPLETION)]),
        ("dropped", [button("Deshacer", callbacks.UNDO_DROP, ITEM)]),
        ("snoozed", [button("Deshacer", callbacks.UNDO_SNOOZE, ITEM, 5)]),
    ],
)
def test_an_acted_line_can_be_undone(state, expected):
    _, keyboard = render(line(state=state))

    assert keyboard == [expected]


@pytest.mark.parametrize("state", ["below", "skipped"])
def test_a_line_with_nothing_to_undo_has_no_button(state):
    _, keyboard = render(line(state=state, links=(WHATSAPP,)))

    assert keyboard == []


def test_a_done_without_a_completion_has_no_button():
    _, keyboard = render(line(state="done"), facts=replace(FACTS, completion_id=None))

    assert keyboard == []


def test_an_undo_among_several_names_its_item():
    _, keyboard = render(line(state="done"), line(OTHER, "Mamá", state="below"))

    assert keyboard == [[button("Deshacer 1", callbacks.UNDO_DONE, ITEM, COMPLETION)]]


def test_each_live_line_has_a_row_of_contact_links():
    _, keyboard = render(line(links=(WHATSAPP, TELEGRAM)))

    assert keyboard == [
        ONE_LIVE,
        [url("Escribirle (WhatsApp)", WHATSAPP.url), url("Escribirle (Telegram)", TELEGRAM.url)],
    ]


def check_line(item_id=ITEM, title="Escribir a mamá"):
    return line(item_id, title, kind="check", links=(WHATSAPP,))


def test_a_check_lists_the_titles_and_ticks_each():
    facts = replace(FACTS, closing=739001)

    text, keyboard = render(check_line(), check_line(OTHER, "Revisar objetivos"), kind="check", facts=facts)

    assert text == "Ayer quedó pendiente:\nEscribir a mamá\nRevisar objetivos\n\nToca lo que sí hiciste."
    assert keyboard == [
        [button("☐ Escribir a mamá", callbacks.TICK, OUTBOX, ITEM, 7, 739001)],
        [button("☐ Revisar objetivos", callbacks.TICK, OUTBOX, OTHER, 7, 739001)],
    ]


@pytest.mark.parametrize(
    "ticked, expected",
    [
        (False, button("☐ Escribir a mamá", callbacks.TICK, OUTBOX, ITEM, 7, 738000)),
        (True, button("Deshacer: Escribir a mamá", callbacks.UNDO_TICK, OUTBOX, ITEM, 738000)),
    ],
)
def test_the_day_the_check_was_sent_with_wins(ticked, expected):
    facts = replace(FACTS, closing=739001, ticked=ticked)

    _, keyboard = render(check_line(), kind="check", facts=facts, check_days={ITEM: 738000})

    assert keyboard == [[expected]]


def test_a_bill_in_a_check_has_its_tick():
    _, keyboard = render(check_line(), kind="check", facts=replace(FACTS, bill=True, closing=739001))

    assert keyboard == [[button("☐ Escribir a mamá", callbacks.TICK, OUTBOX, ITEM, 7, 739001)]]


def test_a_check_line_without_a_closing_day_raises():
    with pytest.raises(ValueError):
        render(check_line(), kind="check")


@pytest.mark.parametrize(
    "repeats, bill, skip",
    [(False, False, False), (True, False, True), (True, True, False)],
    ids=["one-off", "repeat", "bill"],
)
def test_more_options(repeats, bill, skip):
    keyboard = layout.options(line(), replace(FACTS, repeats=repeats, bill=bill))

    skip_button = [button("Saltar esta vez", callbacks.SKIP, ITEM, 739000)] if skip else []
    assert keyboard == [
        [
            button("1 hora", callbacks.SNOOZE, ITEM, "h", 5),
            button("Más tarde", callbacks.SNOOZE, ITEM, "l", 5),
            button("Mañana", callbacks.SNOOZE, ITEM, "t", 5),
            button("Otra fecha", callbacks.ASK_SNOOZE_DATE, ITEM, 5),
        ],
        [
            button("Editar", callbacks.ASK_TITLE, ITEM),
            button("Dejar", callbacks.DROP, ITEM),
            *skip_button,
            button("Volver", callbacks.BACK),
        ],
    ]


def test_snooze_all_options():
    keyboard = layout.snooze_all_options(("hour", "tomorrow"))

    assert keyboard == [
        [
            button("1 hora", callbacks.SNOOZE_ALL, "h"),
            button("Mañana", callbacks.SNOOZE_ALL, "t"),
            button("Otra fecha", callbacks.ASK_SNOOZE_ALL_DATE),
        ],
        [button("Volver", callbacks.BACK)],
    ]


def test_eight_long_lines_keep_every_button_within_64_bytes():
    lines = [line(uuid.UUID(int=2**128 - n), "a" * 200) for n in range(1, 9)]
    facts = replace(FACTS, count=999_999, revision=999_999, day=3_000_000)

    _, keyboard = render(*lines, snooze_all=True, facts=facts)

    data = [each["callback_data"] for row in keyboard for each in row]
    assert len(data) == 17
    assert all(len(each.encode()) <= 64 for each in data)


@pytest.mark.parametrize(
    "text, expected",
    [("a" * 4096, True), ("a" * 4097, False), ("😀" * 2048, True), ("😀" * 2049, False)],
)
def test_fits_counts_utf_16_units(text, expected):
    assert layout.fits(text) is expected
