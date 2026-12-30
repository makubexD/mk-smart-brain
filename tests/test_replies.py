"""What a captured message gets back: its lines and its buttons."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from brain import callbacks, capture, follow_up, items, ledger, lists, replies
from brain.db.session import as_user
from brain.errors import NotFound
from test_delivery_due import admin, conn, user  # noqa: F401  fixtures

# A Monday, so that «el viernes» is the 15th.
AT = datetime(2027, 1, 11, 10, 0, tzinfo=ZoneInfo("America/Lima"))
EXAMPLE = "Pagar la luz antes del viernes 120 soles"


@pytest.fixture
def send(conn, user):
    numbers = iter(range(1, 100))

    def send(message):
        number = next(numbers)
        result = capture.capture(conn, user, AT, message, "telegram", number)
        with as_user(conn, user):
            return result, replies.reply(conn, user, result), items.source_key("telegram", number, 0)

    return send


def labels(keyboard):
    return [[button["text"] for button in row] for row in keyboard]


def all_labels(keyboard):
    return [label for row in labels(keyboard) for label in row]


def codes(keyboard):
    return [callbacks.unpack(button["callback_data"]) for row in keyboard for button in row]


def add_person(conn, user, name):
    return lists.add(conn, user, "person", name)


def test_the_example_of_the_spec(send):
    result, (text, keyboard), _ = send(EXAMPLE)

    assert text == "Guardado: Pagar la luz\n📅 vence vie 15 ene\n💰 120 soles (debo), sin confirmar"
    assert labels(keyboard) == [["Confirmar monto", "Cambiar moneda"], ["✕ Fecha", "✕ Monto", "Editar"]]
    amount = next(part for part in result.parts if part.kind == "amount")
    (confirm, change, _, remove, edit) = codes(keyboard)
    assert (edit[0], callbacks.to_id(edit[1][0])) == (callbacks.ASK_TITLE, result.item_id)
    assert confirm[0] == change[0] == callbacks.CHOOSE_PART
    assert (callbacks.to_id(confirm[1][0]), confirm[1][1], change[1][1]) == (amount.id, "", "?")
    assert (remove[0], callbacks.to_id(remove[1][0])) == (callbacks.REMOVE_PART, amount.id)


def test_a_removed_amount_leaves_the_record(conn, user, send):
    result, _, key = send(EXAMPLE)
    amount = next(part for part in result.parts if part.kind == "amount")
    capture.remove_part(conn, user, amount.id, AT)

    with as_user(conn, user):
        text, keyboard = replies.of_source(conn, user, key)

    assert text.endswith("📅 vence vie 15 ene\n💰 debo")
    assert all_labels(keyboard) == ["✕ Fecha", "✕ Dinero", "Editar"]


def test_a_confirmed_amount_is_no_longer_asked(conn, user, send):
    result, _, key = send(EXAMPLE)
    amount = next(part for part in result.parts if part.kind == "amount")
    capture.confirm_part(conn, user, amount.id, AT, "USD")

    with as_user(conn, user):
        text, keyboard = replies.of_source(conn, user, key)

    assert text.endswith("💰 120 dólares (debo)")
    assert all_labels(keyboard) == ["✕ Fecha", "Editar"]


@pytest.mark.parametrize(
    "message",
    [EXAMPLE, "comprar un regalo para Carla", "¿cuánto debo?", "hoy no trabajo", "estoy en Madrid"],
)
def test_the_stored_message_reads_like_the_first_reply(conn, user, send, message):
    result, first, key = send(message)
    if isinstance(result, capture.Answer):
        return

    with as_user(conn, user):
        assert replies.of_source(conn, user, key) == first


def test_an_unknown_message_key_is_not_found(conn, user):
    with as_user(conn, user), pytest.raises(NotFound):
        replies.of_source(conn, user, "telegram:999:0")


def test_a_message_with_nothing_to_read(send):
    _, (text, keyboard), _ = send("comprar pan")

    assert (text, labels(keyboard)) == ("Guardado: comprar pan", [["Editar"]])


@pytest.mark.parametrize(
    "message, line, offered",
    [
        ("llamar al banco urgente", "❗ urgente", []),
        ("privado revisar el examen", "🔒 privado", []),
        ("regar las plantas cada 3 días", "🔁 cada 3 días", []),
        ("regar las plantas cada 2 o 3 días", "🔁 cada 2 o 3 días", []),
        ("tomar agua cada hora", "⏱ cada hora", []),
        ("enviar el informe insísteme", "insistir", []),
        ("leer en mi rato libre", "🕒 en tu rato libre", []),
        ("llamar al banco", "🕒 en horario de oficina", []),
        ("comprar el regalo cuando me paguen", "⏳ espera a que te paguen", []),
        ("escribir a Carla", "👤 Carla (sin agregar)", ["Agregar Carla"]),
    ],
)
def test_each_kind_has_its_line(send, message, line, offered):
    _, (text, keyboard), _ = send(message)

    assert line in text.split("\n")
    for label in offered:
        assert label in all_labels(keyboard)


def test_the_lines_of_a_turn(conn, user, send):
    add_person(conn, user, "Ana")

    _, (text, keyboard), _ = send("esta semana me toca sacar la basura, la próxima a Ana")

    assert "🔄 por turnos" in text
    assert "👤 Ana" in text
    assert "✕ Turnos" in all_labels(keyboard)


@pytest.mark.parametrize(
    "message, label",
    [("Nora me debe 70 soles", "Deshacer: Nora"), ("Ana me debe 70 soles", "✕ Persona")],
)
def test_the_button_of_a_saved_person_says_undo(conn, user, send, message, label):
    add_person(conn, user, "Ana")

    _, (_, keyboard), _ = send(message)

    assert label in all_labels(keyboard)


def test_a_person_a_project_and_a_category(conn, user, send):
    add_person(conn, user, "Ana")
    lists.add(conn, user, "project", "remodelación")
    lists.add(conn, user, "category", "casa", ["pintar"])

    _, (text, keyboard), _ = send("pintar con Ana la remodelación")

    assert {"👤 Ana", "📁 remodelación", "🏷 casa"} <= set(text.split("\n"))
    assert {"✕ Persona", "✕ Proyecto", "✕ Categoría"} <= set(all_labels(keyboard))


def test_the_people_a_name_may_mean_are_offered(conn, user, send):
    add_person(conn, user, "Ana")
    lists.add(conn, user, "person", "Ana María", ["Ana"])

    _, (text, keyboard), _ = send("comprar un regalo para Ana")

    assert "👤 ¿Quién es?" in text
    assert {"Ana", "Ana María"} <= set(all_labels(keyboard))


def test_a_pay_item_is_offered_when_there_are_several(conn, user, send):
    for title in ("Cobrar sueldo", "Sueldo de clases"):
        item_id = items.create(conn, user, AT, title).item_id
        follow_up.set_repeat(conn, user, item_id, AT, 1, "month")

    _, (text, keyboard), _ = send("comprar el regalo cuando me paguen")

    assert {"Cobrar sueldo", "Sueldo de clases"} <= set(all_labels(keyboard))


def test_the_direction_is_asked_before_the_amount_is_confirmed(send):
    _, (text, keyboard), _ = send("el arreglo del techo 300 soles")

    assert "💰 300 soles, sin confirmar" in text.split("\n")
    assert labels(keyboard)[:2] == [["Lo debo", "Me deben"], ["Lo guardo", "Adelanté"]]
    assert "Confirmar monto" not in all_labels(keyboard)


def test_the_other_time_is_offered(send):
    _, (text, keyboard), _ = send("llamar a mamá a las 7")

    assert "📅 es el lun 11 ene 19:00" in text.split("\n")
    assert "Era 07:00" in all_labels(keyboard)


def test_a_date_of_another_year_says_it(send):
    _, (text, _), _ = send("renovar el pasaporte el 5 de enero")

    assert "📅 es el mié 5 ene 2028" in text.split("\n")


@pytest.mark.parametrize(
    "message, text, offered",
    [
        ("hoy no trabajo", "🌴 día libre lun 11 ene", ["✕ Día libre"]),
        ("vacaciones el viernes", "🌴 día libre vie 15 ene", ["Confirmar"]),
        ("ahora trabajo de 8 a 5", "🗓 trabajo de 08:00 a 17:00", ["Confirmar"]),
        ("estoy en Madrid", "🌍 zona horaria Europe/Madrid", ["Confirmar"]),
    ],
)
def test_the_schedule_messages(send, message, text, offered):
    _, (said, keyboard), _ = send(message)

    assert (said, all_labels(keyboard)) == (text, offered)


def test_a_payment_is_offered_on_the_open_item(conn, user, send):
    add_person(conn, user, "Ana")
    send("le debo 500 soles a Ana")

    _, (text, keyboard), _ = send("le pagué 200 a Ana")

    assert text == "💰 pago de 200 soles, sin confirmar"
    assert len(all_labels(keyboard)) == 1


def test_a_deposit_is_offered_on_what_is_kept(conn, user, send):
    add_person(conn, user, "Ana")
    send("guardé 100 soles de Ana")

    _, (text, keyboard), _ = send("guardé 50 soles de Ana")

    assert text.startswith("💰 50 soles más en «")
    assert text.endswith("», sin confirmar")
    assert all_labels(keyboard) == ["Confirmar"]


def test_answers(conn, user, send):
    _, (nobody, _), _ = send("¿cuánto me debe Bruno?")
    add_person(conn, user, "Ana")
    add_person(conn, user, "Bea")
    lists.add(conn, user, "person", "Beatriz", ["Bea"])
    _, (nothing, _), _ = send("¿cuánto me debe Ana?")
    _, (which, _), _ = send("¿cuánto me debe Bea?")
    result, _, _ = send("Ana me debe 50 soles")
    amount = next(part for part in result.parts if part.kind == "amount")
    capture.confirm_part(conn, user, amount.id, AT)
    send("Ana me debe devolver la maleta")
    send("Ana me debe 10 dólares")
    _, (balance, keyboard), _ = send("¿cuánto me debe Ana?")

    assert nobody == "No tengo a nadie con ese nombre"
    assert nothing == "No hay nada pendiente"
    assert which.split("\n") == ["Bea", "Beatriz"]
    assert "50 soles" in balance.split("\n")
    assert any(line.endswith(": falta el monto") for line in balance.split("\n"))
    assert keyboard == []


def test_a_very_long_title_still_fits(send):
    _, (text, _), _ = send("comprar " + "algo " * 1990)

    assert len(text) < 300
    assert text.endswith("…")


def test_a_removed_part_has_no_line(conn, user, send):
    result, _, key = send("llamar al banco urgente")
    for part in result.parts:
        capture.remove_part(conn, user, part.id, AT)

    with as_user(conn, user):
        text, keyboard = replies.of_source(conn, user, key)

    assert (text, labels(keyboard)) == ("Guardado: llamar al banco urgente", [["Editar"]])


def test_every_button_fits_in_the_limit_of_telegram(conn, user, send):
    lists.add(conn, user, "person", "Ana María de los Santos", ["Ana"])
    add_person(conn, user, "Ana")

    _, (_, keyboard), _ = send("comprar un regalo para Ana antes del viernes 120 soles")

    assert keyboard
    for row in keyboard:
        for button in row:
            assert len(button["callback_data"].encode()) <= callbacks.MAX_DATA_BYTES


def refused_lines(text):
    return [line for line in text.split("\n") if line.startswith("No pude")]


def refuse(*args, **kwargs):
    raise ValueError("refused")


def test_a_turn_with_several_partners_is_said(conn, user, send):
    add_person(conn, user, "Ana")
    lists.add(conn, user, "person", "Ana María", ["Ana"])

    _, (text, _), key = send("esta semana me toca la basura, la próxima a Ana")

    assert refused_lines(text) == ["No pude aplicar: turnos"]
    assert "👤 ¿Quién es?" in text
    with as_user(conn, user):
        assert not refused_lines(replies.of_source(conn, user, key)[0])


def test_a_refused_repeat_is_named(send, monkeypatch):
    monkeypatch.setattr(follow_up, "set_repeat_in", refuse)

    _, (text, _), _ = send("regar las plantas cada 3 días")

    assert refused_lines(text) == ["No pude aplicar: repetir"]


def test_refused_money_is_named_once_and_no_amount_is_offered(send, monkeypatch):
    monkeypatch.setattr(ledger, "set_money_in", refuse)

    _, (text, keyboard), _ = send(EXAMPLE)

    assert refused_lines(text) == ["No pude aplicar: dinero"]
    assert "Confirmar monto" not in all_labels(keyboard)


def test_nothing_refused_says_nothing(send):
    _, (text, _), _ = send(EXAMPLE)

    assert not refused_lines(text)


TUESDAY = datetime(2026, 12, 22, 12, 0, tzinfo=ZoneInfo("America/Lima"))
LATE = TUESDAY.replace(hour=23, minute=55)


@pytest.mark.parametrize(
    "message, at, said_at, past",
    [
        ("el 24 viajo, recuérdame 5 días antes", TUESDAY, None, True),
        ("el 31 viajo, recuérdame 5 días antes", TUESDAY, None, False),
        ("viajo el 24, recuérdame 2 días antes", TUESDAY, None, False),
        ("viajo el 24, recuérdame 2 días antes", LATE + timedelta(minutes=10), LATE, False),
        ("viajo el 24, recuérdame 2 días antes", LATE + timedelta(minutes=10), None, True),
    ],
    ids=["past", "ahead", "today", "handled after midnight", "said after midnight"],
)
def test_a_reminder_day_already_past_is_said(conn, user, message, at, said_at, past):
    result = capture.capture(conn, user, at, message, "telegram", 1, said_at=said_at)
    with as_user(conn, user):
        text, _ = replies.reply(conn, user, result)
        redrawn, _ = replies.of_source(conn, user, items.source_key("telegram", 1, 0))

    assert [line.endswith("(ya pasó)") for line in text.split("\n") if "dic" in line].count(True) == past
    assert redrawn == text
