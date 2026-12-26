"""An item's view: what a number button opens."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from brain import availability, bot, callbacks, follow_up, items, ledger, lists, states
from brain.clock import FixedClock
from brain.layout import day_text, fits
from seed import SEEDS
from test_messages import LATER, NOW, admin, conn, create, no_holidays, user  # noqa: F401  fixtures

GONE = "Eso ya no aplica"
PLACE = ["p", "", "", "1"]


@pytest.fixture
def tap(conn, user):
    def tap(item_id, place=PLACE):
        message = {"message_id": 7, "chat": {"id": 5}}
        handlers = bot.ChatHandlers(FixedClock(LATER), {})
        return handlers.tap(conn, user, {"data": callbacks.pack(callbacks.VIEW, item_id, *place), "message": message})

    return tap


@pytest.fixture
def view(tap):
    """The text and keyboard of an item's view."""

    def view(item_id, place=PLACE):
        out = tap(item_id, place)
        [call] = out.calls
        assert (call.method, out.toast) == ("editMessageText", None)
        return call.params["text"], call.params["reply_markup"]["inline_keyboard"]

    return view


@pytest.fixture
def lines(view):
    return lambda item_id: view(item_id)[0].split("\n")


def bare(conn, user_id, title="Foco", **fields):
    return items.create(conn, user_id, NOW, title, **fields).item_id


def money(conn, user_id, direction, amount=None, paid=None, agreed_total=None, **fields):
    item_id = bare(conn, user_id, **fields)
    ledger.set_money(conn, user_id, item_id, NOW, direction, "PEN", agreed_total)
    for entry_type, value in (("principal", amount), ("repayment", paid)):
        if value is not None:
            ledger.record(conn, user_id, item_id, NOW, entry_type, Decimal(value), f"test:{item_id}:{entry_type}")
    return item_id


def money_lines(shown):
    return [line for line in shown if line.startswith("💰")]


def test_a_bare_item(view, conn, user):
    text, keyboard = view(bare(conn, user))

    title, reminder = text.split("\n")
    assert title == "Foco"
    assert reminder.startswith("⏰ ")
    assert [[button["text"] for button in row] for row in keyboard] == [
        ["✓ Hecho", "Posponer", "Dejar"],
        ["Editar", "Fecha", "Avisos", "Dinero"],
        ["‹ Volver"],
    ]


def test_an_item_with_every_field(view, conn, user):
    category_id = lists.add(conn, user, "category", "Casa")
    project_id = lists.add(conn, user, "project", "Casa nueva")
    person_id = lists.add(conn, user, "person", "Ana")
    item_id = money(
        conn, user, "owe", amount=120, title="Pagar la luz", note="el recibo está en el cajón",
        category_id=category_id, project_id=project_id, people=[(person_id, "counterparty")],
        dates={"due": items.Day(LATER.date(), LATER.date())},
    )  # fmt: skip
    items.link(conn, user, item_id, NOW, bare(conn, user, "Pagar el agua"))
    bare(conn, user, "Revisar los recibos", note="antes de pagar la luz")
    follow_up.set_pace(conn, user, item_id, NOW, 2, "hour")

    text, _ = view(item_id)

    head, tail = text.split("\n\n")
    head = head.split("\n")
    assert head[0] == "Pagar la luz"
    assert head[1].startswith("📅 vence ")
    assert head[2:7] == [
        "🏷 Casa", "📁 Casa nueva", "👤 Ana (a quien pagar)", "💰 Debes: 120 soles", "⏱ cada 2 horas",
    ]  # fmt: skip
    assert head[7].startswith("⏰ Próximo aviso: ")
    assert tail.split("\n") == [
        "Nota: el recibo está en el cajón",
        "Relacionado: Pagar el agua",
        "También lo nombra: Revisar los recibos",
    ]


def test_a_dated_range_and_a_moment(lines, conn, user):
    first, last = LATER.date().replace(month=3, day=28), LATER.date().replace(month=4, day=2)
    ranged = bare(conn, user, dates={"start": items.Day(first, last)})
    moment = bare(conn, user, dates={"on": items.At(datetime(LATER.year + 1, 1, 2, 14, 30, tzinfo=UTC))})

    assert lines(ranged)[1].startswith("📅 desde ")
    assert " al " in lines(ranged)[1]
    assert lines(moment)[1].startswith("📅 es el ")
    assert lines(moment)[1].endswith(" 09:30")  # Lima


def test_a_passed_due_is_marked(lines, conn, user):
    past = LATER.date().replace(year=LATER.year - 1)

    assert lines(bare(conn, user, dates={"due": items.Day(past, past)}))[1].startswith("⚠️ 📅 vence ")


@pytest.mark.parametrize(
    ("direction", "amounts", "shown"),
    [
        ("owe", {}, ["💰 debo, sin monto"]),
        ("owe", {"amount": 120, "paid": 20}, ["💰 Debes: 100 soles"]),
        ("owed", {"amount": 50}, ["💰 Te deben: 50 soles"]),
        ("held", {"amount": 50}, ["💰 Guardas: 50 soles"]),
        ("advance", {"amount": 50, "agreed_total": Decimal(200)}, ["💰 Adelantaste: 50 soles",
                                                                  "💰 Total acordado: 200 soles"]),
    ],
)  # fmt: skip
def test_the_money_lines(lines, conn, user, direction, amounts, shown):
    assert money_lines(lines(money(conn, user, direction, **amounts))) == shown


def test_a_plain_item_has_no_money_line(lines, conn, user):
    assert money_lines(lines(bare(conn, user))) == []


def test_a_repeating_bill_shows_its_direction_only(lines, conn, user):
    item_id = money(conn, user, "owe", dates={"due": items.Day(LATER.date(), LATER.date())})
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "month")

    shown = lines(item_id)

    assert money_lines(shown) == ["💰 debo"]
    assert "🔁 cada mes" in shown


@pytest.mark.parametrize(
    ("direction", "role"),
    [("owe", "a quien pagar"), ("owed", "a quien cobrar"), ("held", "la otra parte"), (None, "la otra parte")],
)
def test_the_counterparty_by_direction(lines, conn, user, direction, role):
    person_id = lists.add(conn, user, "person", "Ana")
    people = {"people": [(person_id, "counterparty")]}
    item_id = money(conn, user, direction, **people) if direction else bare(conn, user, **people)

    assert f"👤 Ana ({role})" in lines(item_id)


@pytest.mark.parametrize(("role", "word"), [("from", "de"), ("for", "para"), ("with", "con")])
def test_the_other_roles(lines, conn, user, role, word):
    person_id = lists.add(conn, user, "person", "Ana")

    assert f"👤 Ana ({word})" in lines(bare(conn, user, people=[(person_id, role)]))


def test_no_next_reminder(lines, conn, admin, user):
    item_id = create(conn, user)
    admin.execute("UPDATE follow_up SET next_fire_at = NULL WHERE item_id = %s", [item_id])

    assert "⏰ Sin aviso programado" in lines(item_id)


def test_a_paid_closed_debt_has_no_money_line(lines, conn, user):
    item_id = money(conn, user, "owe", amount=50, paid=50)
    ledger.done(conn, user, item_id, f"test:done:{item_id}", LATER)

    shown = lines(item_id)

    assert money_lines(shown) == []
    assert shown[-1].startswith("✓ Hecho el ")
    assert not any(line.startswith("⏰") for line in shown)


def test_an_item_dropped_keeping_its_balance_shows_it(lines, conn, user):
    item_id = money(conn, user, "owed", amount=50)
    ledger.drop(conn, user, item_id, f"test:drop:{item_id}", LATER, balance="keep")

    shown = lines(item_id)

    assert money_lines(shown) == ["💰 Te deben: 50 soles"]
    assert shown[-1].startswith("✗ Dejado el ")


def test_many_long_links_still_fit_and_the_later_lines_stay(view, conn, user):
    item_id = bare(conn, user, "Foco", note="😀" * 2000)
    for number in range(100):
        items.link(conn, user, item_id, NOW, bare(conn, user, f"{number} " + "😀" * 190))
    bare(conn, user, "Otro", note="ver Foco")

    text, _ = view(item_id)

    assert fits(text)
    note, links, mentions = text.split("\n\n")[1].split("\n")
    assert note.startswith("Nota: ") and note.endswith("…")
    assert links.startswith("Relacionado: ") and links.endswith("…")
    assert mentions == "También lo nombra: Otro"


def test_a_very_long_title_gives_a_view(lines, conn, user):
    title = lines(bare(conn, user, "a" * 10_000))[0]

    assert title == "a" * 499 + "…"


def test_very_many_people_still_fit(view, conn, user):
    people = [(lists.add(conn, user, "person", f"{number} " + "x" * 190), "with") for number in range(40)]

    text, _ = view(bare(conn, user, people=people))

    assert fits(text)


def test_an_item_of_another_user_is_gone(tap, conn, admin):
    other = uuid.uuid4()
    SEEDS["app_user"](admin, other)

    out = tap(bare(conn, other, "Ajeno"))

    assert (out.calls, out.toast) == ((), GONE)


def test_back_returns_to_the_same_page_and_filter(view, conn, user):
    category_id = lists.add(conn, user, "category", "Casa")
    item_id = bare(conn, user, category_id=category_id)
    place = ["p", callbacks.BY_CATEGORY, category_id, 3]

    _, keyboard = view(item_id, place)

    assert keyboard[-1][0]["callback_data"] == callbacks.pack(callbacks.LIST, *place)


@pytest.mark.parametrize(
    "parts",
    [(), ("short", "p", "", "", "1"), ("AAAAAAAAAAAAAAAAAAAAAA", "p", "", ""), ("AAAAAAAAAAAAAAAAAAAAAA", *PLACE)],
)
def test_a_bad_view_tap_is_gone(conn, user, parts):
    handlers = bot.ChatHandlers(FixedClock(LATER), {})
    message = {"message_id": 7, "chat": {"id": 5}}

    out = handlers.tap(conn, user, {"data": ":".join((callbacks.VIEW, *parts)), "message": message})

    assert (out.calls, out.toast) == ((), GONE)


def test_a_done_plain_item_says_when(lines, conn, user):
    item_id = bare(conn, user)
    states.done(conn, user, item_id, f"test:done:{item_id}", LATER)

    assert lines(item_id)[-1].startswith("✓ Hecho el ")


def test_the_next_reminder_is_in_the_users_zone(lines, conn, admin, user):
    item_id = create(conn, user)
    fire = datetime(LATER.year + 1, 1, 2, 3, 15, tzinfo=UTC)
    admin.execute("UPDATE follow_up SET next_fire_at = %s WHERE item_id = %s", [fire, item_id])

    day = day_text(date(LATER.year + 1, 1, 1), LATER.year)
    assert lines(item_id)[-1] == f"⏰ Próximo aviso: {day} 22:15"  # Lima


@pytest.mark.parametrize(("close", "start"), [(ledger.done, "✓ Hecho el "), (ledger.drop, "✗ Dejado el ")])
def test_the_closing_day_is_in_the_users_zone(lines, conn, user, close, start):
    item_id = bare(conn, user)
    at = datetime(LATER.year + 1, 1, 2, 3, 15, tzinfo=UTC)
    close(conn, user, item_id, f"test:close:{item_id}", at)

    assert lines(item_id)[-1] == start + day_text(date(LATER.year + 1, 1, 1), LATER.year)


def set_lines(shown):
    return [line for line in shown if line.startswith(("❗", "🔒", "🕒", "🧳", "Si lo ignoro", "🔁 Turnos", "⏳"))]


def everything_set(conn, user, awaited_title="Cobrar sueldo"):
    ana = lists.add(conn, user, "person", "Ana")
    item_id = bare(conn, user, urgent=True, is_private=True, people=[(ana, "with")])
    availability.set_moment(conn, user, NOW, item_id, "work")
    availability.set_needs_home(conn, user, NOW, item_id, True)
    follow_up.set_on_ignore(conn, user, item_id, NOW, "escalate")
    follow_up.set_turn(conn, user, item_id, NOW, 7)
    follow_up.set_wait(conn, user, item_id, NOW, bare(conn, user, awaited_title))
    return item_id


def test_what_the_menus_set_has_a_line_each(lines, conn, user):
    assert set_lines(lines(everything_set(conn, user))) == [
        "❗ Urgente",
        "🔒 Privado",
        "🕒 Cuándo: trabajo",
        "🧳 En viaje: se pausa",
        "Si lo ignoro: Insistir más",
        "🔁 Turnos cada 7 días",
        "⏳ Espera a: Cobrar sueldo",
    ]


def test_the_defaults_have_no_line(lines, conn, user):
    item_id = bare(conn, user)
    availability.set_moment(conn, user, NOW, item_id, "free")
    availability.set_needs_home(conn, user, NOW, item_id, False)
    follow_up.set_on_ignore(conn, user, item_id, NOW, "ask")

    assert set_lines(lines(item_id)) == []


def test_a_wait_that_ended_has_no_line(lines, conn, user):
    item_id, other = bare(conn, user), bare(conn, user, "Cobrar")
    follow_up.set_wait(conn, user, item_id, NOW, other)
    states.done(conn, user, other, "done", LATER)

    assert set_lines(lines(item_id)) == []


def test_a_long_awaited_title_is_cut_and_all_fits(view, conn, user):
    text, _ = view(everything_set(conn, user, "x" * 400))

    [wait] = [line for line in text.split("\n") if line.startswith("⏳")]
    assert wait.endswith("…") and len(wait) < 250
    assert fits(text)


def test_a_bill_shows_its_usual_amount_while_it_has_one(lines, conn, user):
    item_id = money(conn, user, "owe", dates={"due": items.Day(LATER.date(), LATER.date())})
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "month")
    ledger.set_usual_amount(conn, user, item_id, NOW, Decimal(50))
    assert money_lines(lines(item_id)) == ["💰 debo", "💰 Monto habitual: 50 soles"]

    ledger.set_usual_amount(conn, user, item_id, NOW, None)

    assert money_lines(lines(item_id)) == ["💰 debo"]
