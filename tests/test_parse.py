import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from brain.parse import Known, read, title

LIMA = ZoneInfo("America/Lima")
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=LIMA)  # a Tuesday

CATEGORIES = {
    "salud": ["cita", "médico", "clínica", "seguro"],
    "casa": ["foco", "remodelación"],
    "trabajo": ["oficina", "reunión", "informe", "objetivos"],
    "dinero": ["pagar", "debo", "factura", "banco"],
    "familia": ["mamá", "papá"],
    "mascota": ["gato", "arena"],
    "compras": ["comprar"],
}
KNOWN = Known(
    people=[("ana", ["Ana"]), ("beto", ["Beto"]), ("rosa", ["Rosa"]), ("mum", ["mamá"])],
    projects=[("flat", "remodelación")],
    categories=list(CATEGORIES.items()),
    work_words=CATEGORIES["trabajo"],
    currency="PEN",
)


def reading(message):
    return read(message, NOW, LIMA, KNOWN, lambda instant: instant.hour < 7)


def shown(part):
    value = part.value
    if part.kind == "date":
        first, last = value["first"][5:], value["last"][5:]
        when = value["at"][5:16] if value["at"] else first if first == last else f"{first}..{last}"
        return f"{value['role']} {when}"
    if part.kind == "repeat":
        more = f"-{value['up_to']}" if value["up_to"] else ""
        return f"repeat {value['repeat_from']} {value['every']}{more} {value['unit']}"
    if part.kind == "pace":
        return f"pace {value['every']} {value['unit']}"
    if part.kind == "person":
        return f"{'+'.join(value['people'])} {value['role']}"
    if part.kind in ("money", "amount", "on_ignore", "moment", "project", "direction"):
        return " ".join([part.kind, *value.values()])
    return part.kind


@pytest.mark.parametrize(
    ("message", "parts", "category", "left"),
    [
        (
            "llamar a la clínica a fines de enero para la cita de febrero",
            ["on 01-25..01-31", "moment office"],
            "salud",
            "llamar a la clínica para la cita de febrero",
        ),
        (
            "terminar las facturas antes de fin de año, en las noches",
            ["due 12-31", "moment free"],
            "dinero",
            "terminar las facturas",
        ),
        (
            "pagarle 900 dólares a Ana antes del 7 de enero, recuérdame desde el 5",
            ["money owe USD", "amount 900 USD", "start 01-05", "due 01-07", "ana counterparty"],
            None,
            "pagarle a Ana",
        ),
        (
            "cuando me paguen enviar 150 dólares a Rosa",
            ["wait", "money owe USD", "amount 150 USD", "rosa counterparty"],
            None,
            "enviar a Rosa",
        ),
        (
            "el 31 viajo, recuérdame 5 días antes que Ana me debe devolver la maleta",
            ["start 12-26", "on 12-31", "ana from", "trip"],
            None,
            "viajo, Ana me debe devolver la maleta",
        ),
        (
            "tengo 2 mil soles de mamá guardados",
            ["money held PEN", "amount 2000 PEN", "mum counterparty"],
            "familia",
            "tengo de mamá guardados",
        ),
        (
            "ir al seguro con Ana los primeros días de enero",
            ["on 01-01..01-07", "ana with"],
            "salud",
            "ir al seguro con Ana",
        ),
        (
            "comprar flores para Ana cada 15 días",
            ["repeat date 15 day", "ana for"],
            "compras",
            "comprar flores para Ana",
        ),
        (
            "recordarle a Beto que revisemos los colores de la remodelación",
            ["beto for", "project flat"],
            "casa",
            "recordarle a Beto que revisemos los colores de la remodelación",
        ),
        (
            "adelanté 4 mil soles a Beto de la remodelación",
            ["money advance PEN", "amount 4000 PEN", "beto counterparty", "project flat"],
            "casa",
            "adelanté a Beto de la remodelación",
        ),
        (
            "arreglar el foco, recuérdame a diario cada hora hasta que lo haga",
            ["pace 1 hour", "on_ignore never"],
            "casa",
            "arreglar el foco",
        ),
        (
            "Rosa me debe 80 soles, a más tardar fin de mes",
            ["money owed PEN", "amount 80 PEN", "rosa counterparty", "due 12-31"],
            None,
            "Rosa me debe",
        ),
        (
            "revisar los objetivos del trabajo todos los días",
            ["repeat date 1 day", "moment work"],
            "trabajo",
            "revisar los objetivos del trabajo",
        ),
        (
            "escribir a mamá al menos cada 2 o 3 días",
            ["repeat done 2-3 day", "mum for"],
            "familia",
            "escribir a mamá",
        ),
        ("esta semana me toca el arenero, la próxima a Ana", ["turn", "ana with"], None, "el arenero"),
        ("comprar arena lo antes posible", ["urgent"], "compras", "comprar arena"),
        ("preguntar a Beto cómo quedó el estudio", ["beto from"], None, "preguntar a Beto cómo quedó el estudio"),
        ('pagar "plan 5 de mayo"', [], "dinero", 'pagar "plan 5 de mayo"'),
        ("🔒 cita médica el viernes", ["lock", "on 12-25"], "salud", "cita médica"),
        ("ordenar en la mañana", [], None, "ordenar en la mañana"),
        ("llamar a Ana a las 8", ["on 12-22T20:00"], None, "llamar a Ana"),
    ],
)
def test_a_message(message, parts, category, left):
    found = reading(message)

    seen = [shown(part) for part in found.parts if part.kind != "category"]
    assert sorted(seen) == sorted(parts)
    assert [part.value["category"] for part in found.parts if part.kind == "category"] == (
        [category] if category else []
    )
    assert found.title == left


@pytest.mark.parametrize(
    ("message", "name"),
    [
        ("revisar el proyecto de tesis todos los días", "Tesis"),
        ("avanzar el proyecto de tesis urgente", "Tesis"),
        ("el proyecto de tesis insísteme", "Tesis"),
        ("terminar el proyecto urgente", None),
        ("el proyecto de la empresa debe salir pronto", "Empresa"),
        ("el proyecto de este mes", None),
        ("entregar el proyecto final", None),
        ("enviar el proyecto terminado", None),
        ("terminar el proyecto de Ana cada semana", None),
    ],
)
def test_a_new_project_is_named_with_no_word_read_as_something_else(message, name):
    names = [part.value["name"] for part in reading(message).parts if part.kind == "new_project"]

    assert names == ([name] if name else [])


def test_only_a_date_keeps_the_line_as_title():
    assert reading("mañana").title == "mañana"


def test_a_currency_with_no_verb_offers_the_direction():
    kinds = [part.kind for part in reading("80 soles de luz").parts]

    assert kinds == ["direction", "amount"]


def test_a_repeating_item_keeps_the_sum():
    found = reading("debo 120 soles de internet cada mes")

    assert "amount" not in [part.kind for part in found.parts]
    assert found.title == "debo 120 soles de internet"


def test_a_time_with_a_weekly_day_is_on_that_day():
    found = reading("correr cada lunes a las 9")

    assert [shown(part) for part in found.parts] == ["on 12-28T09:00", "repeat date 1 week"]
    assert found.title == "correr"


def test_the_title_takes_back_the_words_of_a_removed_part():
    message = "comprar arena lo antes posible"
    found = reading(message)

    assert title(message, found.parts[:0]) == message


def test_nothing_read_shows_no_words():
    assert "arena" not in repr(reading("comprar arena"))
    assert "Ana" not in repr(KNOWN)


def test_a_long_message_is_read_in_time():
    message = ("cada a las el " * 800)[:10_000]

    started = time.perf_counter()
    reading(message)

    assert time.perf_counter() - started < 1


@pytest.mark.parametrize(
    "message",
    [
        "reunión el 15/03 a las 8 pm",
        "reunión 15/03 a las 8 pm",
        "reunión el viernes de la próxima semana a las 8 pm",
        "reunión el 28 del próximo mes a las 10 am",
        "reunión el 15 de marzo 2028 a las 10 am",
        "del lunes al viernes a las 8 trabajar",
        "cada lunes y miércoles a las 7 pm gimnasio",
        "cada día 5 a las 9 am pagar",
    ],
)
def test_no_time_when_its_day_or_repeat_was_refused(message):
    found = reading(message)

    assert not [part for part in found.parts if part.kind in ("date", "repeat")]
    assert found.title == message


@pytest.mark.parametrize(
    ("message", "when"),
    [
        ("reunión a las 8 pm", "on 12-22T20:00"),
        ("reunión mañana a las 8 pm", "on 12-23T20:00"),
        ("en la mañana reunión a las 8 pm", "on 12-22T20:00"),
        ("comprar 1/2 kilo a las 8 pm", "on 12-22T20:00"),
        ("atención 24/7 a las 8 pm", "on 12-22T20:00"),
    ],
)
def test_a_time_with_no_refused_day_is_read(message, when):
    assert [shown(part) for part in reading(message).parts if part.kind == "date"] == [when]


@pytest.mark.parametrize(
    "message",
    [
        "reunión el lunes 15/03 a las 8 pm",
        "reunión el viernes 15-03 a las 8 pm",
        "reunión 15/3/2027 a las 8 pm",
        "reunión 15-03-2027 a las 8 pm",
        "cada día 1 de cada mes a las 9 am pagar",
        "cada día 1 a las 9 am pagar",
    ],
)
def test_no_time_when_a_day_written_another_way_was_refused(message):
    found = reading(message)

    assert not [part for part in found.parts if part.kind in ("date", "repeat")]
    assert found.title == message


@pytest.mark.parametrize(
    "message",
    [
        "reunión el 32 de enero a las 8 pm",
        "reunión el lunes 32 de enero a las 8 pm",
        "viaje del 5 al 32 de enero",
        "reunión 15/3/27 a las 8 pm",
        "reunión 15-3-27 a las 8 pm",
        "reunión el 15/13 a las 8 pm",
    ],
)
def test_no_date_is_read_from_part_of_an_impossible_one(message):
    found = reading(message)

    assert not [part for part in found.parts if part.kind == "date"]
    assert found.title == message


@pytest.mark.parametrize("message", ["tomar el 45 a las 8 pm", "ver el 2-45 a las 8 pm"])
def test_a_number_that_is_no_day_leaves_the_time(message):
    assert [shown(part) for part in reading(message).parts if part.kind == "date"] == ["on 12-22T20:00"]


@pytest.mark.parametrize(
    "message",
    [
        "cada día 1 pago la renta",
        "cada día 1 pagarle a Ana",
        "cada día 1 sin falta",
        "cada día 1 y 15 a las 9 am pagar",
        "pagar cada día 1 del mes a las 9 am",
    ],
)
def test_one_before_an_unlisted_word_is_no_daily_repeat(message):
    assert not [part for part in reading(message).parts if part.kind == "repeat"]


@pytest.mark.parametrize(
    "message",
    [
        "pagar cada día 1 del mes a las 9 am",
        "cada día 1 y 15 a las 9 am pagar",
        "pagar los días 1 y 15 de cada mes a las 9 am",
    ],
)
def test_days_of_the_month_give_no_date(message):
    found = reading(message)

    assert not [part for part in found.parts if part.kind in ("date", "repeat")]
    assert found.title == message


@pytest.mark.parametrize(
    "message",
    ["tomar cada día 1 pastilla a las 8 pm", "todos los días 1 pastilla a las 8 pm"],
)
def test_one_thing_a_day_is_a_daily_repeat(message):
    assert {shown(part) for part in reading(message).parts} >= {"repeat date 1 day", "on 12-22T20:00"}


@pytest.mark.parametrize(
    ("message", "offered"),
    [
        ("comprar pan y que Nora debe traer leche", ["Nora"]),
        ("la maleta que Nora tiene que darme", ["Nora"]),
        ("la maleta que Nora me tiene que dar", ["Nora"]),
        ("pagar el recibo que Luz debe revisar, 50 soles", ["Luz"]),
        ("recordar que debo llamar", []),
        ("creo que Mañana debe llover", []),
        ("el informe que Siempre debe salir", []),
        ("dile que nora debe venir", []),
        ("LO QUE SE DEBE PAGAR HOY", []),
    ],
)
def test_a_name_that_must_do_something_is_offered_with_no_role(message, offered):
    people = [part.value for part in reading(message).parts if part.kind in ("new_person", "person")]

    assert people == [{"name": name, "role": None} for name in offered]


@pytest.mark.parametrize(
    ("message", "offered"),
    [
        ("pintar la sala, es el proyecto nuevo", []),
        ("avanzar el proyecto pendiente", []),
        ("el proyecto NUEVO de la semana", []),
        ("Terminar Proyecto Final", []),
        ("avanzar el proyecto principal", []),
        ("comprar pintura, proyecto Casa Final", ["Casa Final"]),
        ("cotizar el proyecto Nueva Era", ["Nueva Era"]),
        ("terminar el proyecto final", []),
        ("PROYECTO PARA MAÑANA", []),
        ("PROYECTO A LAS 5", []),
        ("proyecto Feria para Ana", ["Feria"]),
        ("proyecto de Ana y también el proyecto Terraza", ["Terraza"]),
        ("avanzar el proyecto de la casa nueva", ["Casa nueva"]),
        ("el proyecto de la casa grande", ["Casa grande"]),
        ("el proyecto de otra tienda", ["Otra tienda"]),
        ("comprar tablas, proyecto terraza", ["Terraza"]),
    ],
)
def test_the_name_offered_for_a_new_project(message, offered):
    assert [part.value["name"] for part in reading(message).parts if part.kind == "new_project"] == offered


@pytest.mark.parametrize(
    ("message", "owners"),
    [
        ("guardar 300 soles de mi tía Carla y de mi tía Rosa", []),
        ("guardar 300 soles de mi tía Rosa hasta el lunes, de mi tía Rosa", ["rosa counterparty"]),
        ("guardar 300 soles de mi tía Rosa y de mi tía Carla", []),
        ("guardar 300 soles de mi tía rosa y de mi tía carla", []),
        ("guardar 300 soles de mi tía carla y de mi tía rosa", []),
        ("guardar 300 soles de mi tía Rosa Paz y de mi tía Rosa", []),
        ("guardar 300 soles de mi tía Carla y de mi tía", []),
        ("guardar 300 soles de mi tía carla y de mi tía lucía", []),
        ("guardar 300 soles de mi tía Rosa", ["rosa counterparty"]),
        ("guardar 100 soles de mi tía Rosa y 50 de mi tía Rosa", ["rosa counterparty"]),
    ],
)
def test_money_kept_for_two_relatives_is_nobodys(message, owners):
    parts = reading(message).parts

    assert [shown(part) for part in parts if part.kind == "person"] == owners
    assert not [part for part in parts if part.kind == "new_person" and part.value["role"] == "counterparty"]


@pytest.mark.parametrize(
    ("message", "urgent", "left"),
    [
        ("pagar la luz que es muy urgente", True, "pagar la luz que es muy urgente"),
        ("pagar la luz, es demasiado urgente", True, "pagar la luz, es demasiado urgente"),
        ("pagar la luz, es tan urgente", True, "pagar la luz, es tan urgente"),
        ("pagar lo más urgente", True, "pagar lo más urgente"),
        ("llamar a Ana, muy urgente", True, "llamar a Ana, muy urgente"),
        ("pagar la luz, urgente", True, "pagar la luz"),
        ("pagar la luz lo antes posible", True, "pagar la luz"),
        ("pagar la luz, no es muy urgente", False, "pagar la luz, no es muy urgente"),
        ("pagar la luz, no es tan urgente", False, "pagar la luz, no es tan urgente"),
        ("pagar la luz, no está urgente", False, "pagar la luz, no está urgente"),
        ("pagar la luz, no es lo más urgente", False, "pagar la luz, no es lo más urgente"),
        ("pagar la luz, no es más urgente", False, "pagar la luz, no es más urgente"),
        ("pagar la luz, tampoco es urgente", False, "pagar la luz, tampoco es urgente"),
    ],
)
def test_an_urgent_word_the_sentence_needs_stays_in_the_title(message, urgent, left):
    found = reading(message)

    assert ("urgent" in [part.kind for part in found.parts]) == urgent
    assert found.title == left


@pytest.mark.parametrize(
    ("message", "parts"),
    [
        ("pagar las cuotas que vencen el viernes", ["due 12-25"]),
        ("los recibos que caducan mañana", ["due 12-23"]),
        ("las facturas vencen el viernes", ["due 12-25"]),
        ("Ana me debe 80 vencen el viernes", ["due 12-25", "money owed PEN", "amount 80 PEN", "ana counterparty"]),
        ("llamar al banco, esta semana, no", []),
        ("llamar al banco, esta semana, no\nllamar a Ana", []),
        ("llamar al banco esta semana, ya no", []),
        ("llamar al banco esta semana, que viene Ana", ["on 12-22..12-27"]),
        ("llamar al banco esta semana, no la próxima", ["on 12-22..12-27"]),
        ("llamar al banco esta semana, no puedo el lunes", ["on 12-28"]),
        ("llamar al banco esta semana, no?", ["on 12-22..12-27"]),
    ],
)
def test_more_ways_to_fall_due_and_to_deny_this_week(message, parts):
    kinds = ("date", "money", "amount", "person")

    assert [shown(part) for part in reading(message).parts if part.kind in kinds] == parts


@pytest.mark.parametrize("message", ["pagar las cuotas que vencen el viernes", "los recibos que caducan mañana"])
def test_a_due_day_after_que_keeps_the_title_whole(message):
    assert reading(message).title == message


@pytest.mark.parametrize(
    ("message", "left"),
    [
        ("el 30 tengo feria, recuérdame 3 días antes que debo comprar toldo", "tengo feria, debo comprar toldo"),
        ("recuérdame mañana que hay que sacar la basura", "hay que sacar la basura"),
        ("recuérdame cada día que debo tomar agua", "debo tomar agua"),
        ("recuérdame cuando me paguen que debo pagar el gas", "debo pagar el gas"),
        ("comprar pan, recuérdame el lunes que estoy en casa", "comprar pan"),
        ("avísame el viernes que viene", "que viene"),
        ("avísame que debo llevar sillas", "avísame que debo llevar sillas"),
        ("recuérdame mañana que es cumple de Ana", "recuérdame mañana que es cumple de Ana"),
        ("recuérdame el lunes a las 8 que debo llevar sillas", "debo llevar sillas"),
    ],
)
def test_the_que_after_a_request_leaves_with_it(message, left):
    assert reading(message).title == left


@pytest.mark.parametrize(
    ("message", "waits"),
    [
        ("pagar el gas cuando cobre", True),
        ("cuando cobre pagar el gas", True),
        ("cuando cobre mi sueldo pagar el gas", True),
        ("pagar el gas apenas me paguen", True),
        ("pagar el gas cuando me depositen", True),
        ("pagar el gas cuando voy a cobrar", True),
        ("comprar pan cuando cobre a fin de mes", True),
        ("que no se olvide pagar el gas cuando cobre", True),
        ("confirmar la cita cuando me paguen", True),
        ("cuando cobre le devuelvo a Ana", True),
        ("cuando me paguen me compro zapatos", True),
        ("avisarme cuando cobre a la señora Nora", False),
        ("preguntar en la oficina cuándo voy a cobrar", False),
        ("averiguar cuándo me depositen el bono", False),
        ("no sé cuando voy a cobrar, llamar al contador", False),
        ("cuando cobre el alquiler pagar el gas", False),
        ("cuando cobre la deuda de Ana ir al banco", False),
        ("avisar a Beto cuando me depositen la garantía", False),
        ("cuando cobre Ana pedirle los 50 soles", False),
        ("pagar el gas el 30, que es cuando voy a cobrar", False),
        ("avisar el 5 de enero que es cuando me paguen", False),
        ("apenas me paguen el alquiler, pagar el gas", False),
        ("en cuanto me paguen los 50 soles, ir al banco", False),
        ("cuando cobre 50 soles de Beto pagar el gas", False),
        ("cuando cobre ana pedirle el recibo", False),
        ("cuando cobre lo de Ana ir al banco", False),
        ("avisar a Beto a las 5 cuando me depositen la garantía", False),
        ("cuando cobre compro pan", False),
        ("cuando cobre el 50% del alquiler pagar el gas", False),
        ("cuando me depositen el 10% de la garantía avisar a Beto", False),
        ("cuando cobre el viernes el alquiler, pagar el gas", False),
        ("cuando cobre mañana el alquiler ir al banco", False),
        ("cuando cobre a las 5 la deuda de Ana ir al banco", False),
        ("cuando cobre hoy a Beto los 50 soles, ir al banco", False),
        ("cuando cobre alquiler pagar el gas", False),
        ("cuando cobre omar devolverle el libro", False),
        ("cuando cobre JAVIER devolverle el libro", False),
        ("cuando cobre $50 de Beto pagar el gas", False),
        ("preguntar a Ana cuando me depositen", False),
        ("preguntar al jefe cuando voy a cobrar", False),
        ("no se cuando voy a cobrar, llamar al contador", False),
        ("no sé todavía cuando voy a cobrar", False),
        ("pregúntale a Ana cuando me depositen", False),
        ("llamar al contador para ver cuando me depositen", False),
        ("İ preguntar cuando me paguen", False),
        ("cuando me paguen parte del alquiler comprar pan", False),
        ("cuando cobre carlos devolverle el libro", False),
        ("cuando cobre carla devolverle el libro", False),
        ("cuando cobre primer mes de alquiler pagar el gas", False),
        ('cuando cobre "el alquiler" pagar el gas', False),
        ("cuando cobre £50 de Beto pagar el gas", False),
        ("cuando cobre -50 a Beto pagar el gas", False),
        ("cuando cobre (el alquiler) pagar el gas", False),
        ("cuando cobre el 50.5% del alquiler pagar el gas", False),
        ("cuando cobre el 50,5% del alquiler pagar el gas", False),
        ("cuando cobre el 5/1 el alquiler pagar el gas", False),
        ("cuando cobre el 5-1 el alquiler pagar el gas", False),
        ("cuando cobre a las 5.30 el alquiler pagar el gas", False),
        ("preguntar a Ana y a Beto cuando me depositen", False),
        ("preguntar a mi jefe directo de ventas cuando me paguen", False),
        ("preguntarle bien a Ana cuando me depositen", False),
        ("consultar con Ana cuando me depositen", False),
        ("consulta cuando me depositen", False),
        ("revisar cuando me depositen", False),
        ("dime cuando me depositen", False),
        ("no me acuerdo cuando voy a cobrar", False),
        ("preguntar a Ana a las 5:30 cuando me depositen", False),
        ("preguntar a la Sra. Ana cuando me depositen", False),
        ("preguntar a Ana, la contadora, cuando me depositen", False),
        ("preguntar a la encargada de recursos humanos de la oficina central cuando me depositen", False),
        ("confirmar con Ana cuando me depositen", False),
        ("ver con Ana cuando me depositen", False),
        ("pregúntales cuando me depositen", False),
        ("que Ana me diga cuando me depositen", False),
        ("no recuerdo cuando voy a cobrar", False),
        ("cuando me paguen cualquier deuda ir al banco", False),
        ("dime por favor cuando me depositen", False),
        ("dime si sabes cuando me depositen", False),
        ("no me acuerdo bien cuando voy a cobrar", False),
        ("no recuerdo bien cuando voy a cobrar", False),
        ("consulta la fecha cuando me depositen", False),
        ("consulta a la contadora nueva de la oficina cuando me depositen", False),
        ("revisar bien cuando me depositen", False),
        ("cuando me paguen pagar la consulta", True),
        ("comprar zapatos cuando cobre el 5/1", True),
        ("comprar zapatos cuando me paguen por favor", True),
        ("comprar zapatos cuando me paguen y pagar el gas", True),
        ("comprar zapatos cuando me paguen esta semana", True),
        ("comprar zapatos cuando me paguen la quincena", True),
        ("comprar zapatos cuando me paguen - urgente", True),
        ("comprar zapatos cuando cobre el viernes que viene", True),
        ("comprar zapatos cuando cobre el 5 de enero", True),
        ("comprar zapatos cuando cobre a las 5:30 de la tarde", True),
    ],
)
def test_only_the_users_own_pay_is_waited_for(message, waits):
    assert ("wait" in [part.kind for part in reading(message).parts]) == waits


@pytest.mark.parametrize(
    "message",
    ["pagar el gas cuando cobre mi sueldo", "cuando cobre mi sueldo pagar el gas"],
)
def test_the_pays_own_words_leave_with_the_wait(message):
    assert reading(message).title == "pagar el gas"


@pytest.mark.parametrize(
    "message",
    [
        "recuérdame el lunes qué le debo a Ana",
        "recuérdame mañana qué falta comprar",
        "avísame el viernes qué traer",
    ],
)
def test_a_question_word_after_a_request_stays(message):
    assert "qué" in reading(message).title


@pytest.mark.parametrize("repeated", ["cuando cobre xx ", "luego de cobrar xx "])
def test_many_pay_phrases_are_read_in_time(repeated):
    message = (repeated * 800)[:10_000]

    started = time.perf_counter()
    reading(message)

    assert time.perf_counter() - started < 1


def test_a_time_is_kept_when_what_is_collected_is_no_pay():
    parts = reading("avisar a Beto a las 5 cuando me depositen la garantía").parts

    assert [part.kind for part in parts if part.kind == "date"] == ["date"]
