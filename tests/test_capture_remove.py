import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from psycopg import Connection

from brain import capture, follow_up, items, ledger, lists, states
from brain.db.session import as_user
from brain.errors import NotFound
from conftest import USER_A, USER_B
from test_capture_confirm import sent_message
from test_capture_create import AT, app, send, stored  # noqa: F401  `app` is a fixture

LIMA = ZoneInfo("America/Lima")
PAYDAY = items.Day(date(2026, 12, 31), date(2026, 12, 31))


def part_of(result: capture.Captured, kind: str, role: str | None = None) -> uuid.UUID:
    [part] = [p for p in result.parts if p.kind == kind and (role is None or p.value["role"] == role)]
    return part.id


def remove(conn: Connection, result: capture.Captured, kind: str, role: str | None = None) -> str:
    return capture.remove_part(conn, USER_A, part_of(result, kind, role), AT).status


def statuses(conn: Connection, result: capture.Captured) -> dict[str, str]:
    with as_user(conn, USER_A):
        query = "SELECT kind, status FROM capture_part WHERE item_id = %s"
        return dict(conn.execute(query, [result.item_id]).fetchall())


def money(conn: Connection, item_id: uuid.UUID) -> tuple | None:
    with as_user(conn, USER_A):
        return conn.execute("SELECT direction, currency FROM money WHERE item_id = %s", [item_id]).fetchone()


# (message, the kind removed, the key of `stored` it sets, the words that come back)
SINGLE = {
    "on": ("comprar arena el viernes", "date", "dates", "el viernes"),
    "pace": ("arreglar el foco cada hora", "pace", "pace", "cada hora"),
    "on_ignore": ("arreglar el foco hasta que lo haga", "on_ignore", "on_ignore", "hasta que lo haga"),
    "urgent": ("comprar arena lo antes posible", "urgent", "urgent", "lo antes posible"),
    "moment": ("llamar a la clínica", "moment", "moment", ""),
    "person": ("escribir a mamá", "person", "people", ""),
    "project": ("ver la remodelación", "project", "project", ""),
    "category": ("comprar arena", "category", "category", ""),
    "lock": ("🔒 comprar arena", "lock", "private", "🔒"),
    "amount": ("pagarle 900 dólares a Ana", "amount", None, "900 dólares"),
}


@pytest.mark.parametrize(("message", "kind", "key", "words"), SINGLE.values(), ids=SINGLE)
def test_a_part_is_removed(app: Connection, message: str, kind: str, key: str | None, words: str) -> None:
    result = send(app, message)
    before = stored(app, result.item_id)

    assert remove(app, result, kind) == "removed"

    after = stored(app, result.item_id)
    assert key is None or (key in before and key not in after)
    assert words in after["title"]


def test_every_word_back_gives_the_message(app: Connection) -> None:
    message = "comprar arena el viernes, urgente"
    result = send(app, message)

    remove(app, result, "urgent")
    remove(app, result, "date")

    assert stored(app, result.item_id)["title"] == message


def test_a_second_tap_changes_nothing(app: Connection) -> None:
    result = send(app, "comprar arena urgente")
    remove(app, result, "urgent")
    items.edit(app, USER_A, result.item_id, AT, urgent=True)

    assert remove(app, result, "urgent") == "removed"
    assert stored(app, result.item_id)["urgent"]


def test_an_edited_title_stays(app: Connection) -> None:
    result = send(app, "comprar arena urgente")
    items.edit(app, USER_A, result.item_id, AT, title="arena para el gato")

    remove(app, result, "urgent")

    assert stored(app, result.item_id)["title"] == "arena para el gato"


def test_a_value_changed_by_hand_is_left(app: Connection) -> None:
    result = send(app, "ver la clínica el viernes")
    moved = items.Day(date(2027, 1, 4), date(2027, 1, 4))
    items.set_date(app, USER_A, result.item_id, AT, "on", moved)
    items.edit(app, USER_A, result.item_id, AT, category_id=None)

    assert remove(app, result, "date") == "applied"
    assert remove(app, result, "category") == "applied"
    assert stored(app, result.item_id)["dates"] == {"on": "01-04"}


def test_money_takes_its_amount_with_it(app: Connection) -> None:
    result = send(app, "pagarle 900 dólares a Ana")

    assert remove(app, result, "money") == "removed"

    assert money(app, result.item_id) is None
    assert statuses(app, result)["amount"] == "removed"
    assert stored(app, result.item_id)["title"] == "pagarle 900 dólares a Ana"


def test_a_record_changed_by_hand_is_left(app: Connection) -> None:
    result = send(app, "pagarle 900 dólares a Ana")
    ledger.set_money(app, USER_A, result.item_id, AT, "owed", "USD")

    assert remove(app, result, "money") == "applied"
    assert money(app, result.item_id) == ("owed", "USD")


def test_money_with_an_entry_is_not_removed(app: Connection) -> None:
    result = send(app, "pagarle 900 dólares a Ana")
    ledger.record(app, USER_A, result.item_id, AT, "principal", 900, "k1")

    assert remove(app, result, "money") == "applied"
    assert money(app, result.item_id) == ("owe", "USD")
    assert statuses(app, result)["amount"] == "offered"


def test_the_direction_takes_its_amount_with_it(app: Connection) -> None:
    result = send(app, "80 soles de luz")

    remove(app, result, "direction")

    assert statuses(app, result)["amount"] == "removed"
    assert stored(app, result.item_id)["title"] == "80 soles de luz"


def test_waiting_ends(app: Connection) -> None:
    pay = items.create(app, USER_A, AT, "Cobrar sueldo", dates={"on": PAYDAY}).item_id
    follow_up.set_repeat(app, USER_A, pay, AT, 1, "month")
    result = send(app, "cuando me paguen llamar al banco")

    assert remove(app, result, "wait") == "removed"

    with as_user(app, USER_A):
        query = "SELECT waits_for_item_id FROM follow_up WHERE item_id = %s"
        assert app.execute(query, [result.item_id]).fetchone() == (None,)


def test_a_repeat_takes_back_the_date_it_made(app: Connection) -> None:
    message = "comprar flores para Ana cada 15 días"
    result = send(app, message)

    assert remove(app, result, "repeat") == "removed"

    found = stored(app, result.item_id)
    assert not {"repeat", "dates"} & set(found)
    assert found["title"] == message


def test_a_repeat_with_two_numbers_takes_back_both_dates(app: Connection) -> None:
    result = send(app, "escribir a mamá al menos cada 2 o 3 días")

    remove(app, result, "repeat")

    assert not {"repeat", "dates"} & set(stored(app, result.item_id))


def test_a_weekly_day_stays_when_the_repeat_goes(app: Connection) -> None:
    result = send(app, "correr cada lunes")

    remove(app, result, "repeat")

    found = stored(app, result.item_id)
    assert "repeat" not in found
    assert found["dates"] == {"on": "12-28"}


def test_removing_the_date_that_repeats_removes_both(app: Connection) -> None:
    result = send(app, "correr cada lunes")

    assert remove(app, result, "date") == "removed"

    assert statuses(app, result) == {"date": "removed", "repeat": "removed"}
    assert stored(app, result.item_id) == {"title": "correr cada lunes"}


@pytest.mark.parametrize(
    ("kind", "dates", "repeat"),
    [("repeat", {"start": "01-05"}, None), ("date", {"due": "01-06"}, "done 2-3 day")],
)
def test_a_start_with_a_slack_repeat(app: Connection, kind: str, dates: dict, repeat: str | None) -> None:
    result = send(app, "escribir a mamá cada 2 o 3 días desde el 5")

    assert remove(app, result, kind) == "removed"

    found = stored(app, result.item_id)
    assert found["dates"] == dates
    assert found.get("repeat") == repeat


def test_a_day_that_a_slack_repeat_turned_into_ends_can_be_removed(app: Connection) -> None:
    result = send(app, "escribir a mamá cada 2 o 3 días el viernes")

    assert remove(app, result, "date") == "removed"

    assert not {"repeat", "dates"} & set(stored(app, result.item_id))


def test_another_role_is_removed_alone(app: Connection) -> None:
    result = send(app, "pagar 100 soles antes del 7 cada mes, recuérdame desde el 5")

    assert remove(app, result, "date", "start") == "removed"

    found = stored(app, result.item_id)
    assert found["dates"] == {"due": "01-07"}
    assert found["repeat"] == "date 1 month"


def test_after_a_done_the_repeat_ends_and_the_date_stays(app: Connection) -> None:
    result = send(app, "comprar flores para Ana cada 15 días")
    states.done(app, USER_A, result.item_id, "k1", AT)

    assert remove(app, result, "repeat") == "removed"

    found = stored(app, result.item_id)
    assert "repeat" not in found
    assert found["dates"] == {"on": "01-06"}


def test_a_swapped_time_is_removed(app: Connection) -> None:
    result = send(app, "llamar a Ana a las 8")
    other = items.At(datetime(2026, 12, 23, 8, 0, tzinfo=LIMA))
    items.set_date(app, USER_A, result.item_id, AT, "on", other)

    assert remove(app, result, "date") == "removed"
    assert "dates" not in stored(app, result.item_id)


@pytest.mark.parametrize("kind", ["turn", "person"])
def test_a_turn_goes_alone_or_with_its_person(app: Connection, kind: str) -> None:
    result = send(app, "esta semana me toca el arenero, la próxima a Ana")

    assert remove(app, result, kind) == "removed"

    found = stored(app, result.item_id)
    assert "turn" not in found
    assert ("people" in found) == (kind == "turn")
    assert statuses(app, result)["turn"] == "removed"


def test_an_offered_part_is_dismissed(app: Connection) -> None:
    result = send(app, "almorzar con Carla")

    assert remove(app, result, "new_person") == "removed"


def test_another_users_part_is_not_found(app: Connection) -> None:
    result = send(app, "comprar arena urgente")

    with pytest.raises(NotFound):
        capture.remove_part(app, USER_B, part_of(result, "urgent"), AT)


def test_a_removal_that_changes_the_title_marks_the_message(app: Connection, fresh_database: str) -> None:
    result = send(app, "comprar arena el viernes")
    marked = sent_message(fresh_database, app, result.item_id)

    remove(app, result, "date")

    assert marked() == {result.item_id}


def people_named(conn: Connection, name: str) -> list[bool]:
    """Whether each entry of that name is archived."""
    with as_user(conn, USER_A):
        query = "SELECT archived_at IS NOT NULL FROM person WHERE user_id = %s AND name = %s"
        return [row[0] for row in conn.execute(query, [USER_A, name])]


@pytest.mark.parametrize("message", ["Nora me debe 70 soles", "debo 70 soles a Nora"])
def test_undoing_a_saved_person_archives_them(app: Connection, message: str) -> None:
    result = send(app, message)

    assert remove(app, result, "person") == "removed"

    assert "people" not in stored(app, result.item_id)
    assert people_named(app, "Nora") == [True]
    assert statuses(app, result)["amount"] == "offered"


def test_a_person_known_before_is_not_archived(app: Connection) -> None:
    result = send(app, "Ana me debe 70 soles")

    assert remove(app, result, "person") == "removed"

    assert "people" not in stored(app, result.item_id)
    assert people_named(app, "Ana") == [False]


def test_a_person_restored_by_the_message_is_archived_again(app: Connection) -> None:
    lists.archive(app, USER_A, "person", lists.add(app, USER_A, "person", "Nora"), AT)
    result = send(app, "Nora me debe 70 soles")
    assert people_named(app, "Nora") == [False]

    assert remove(app, result, "person") == "removed"

    assert people_named(app, "Nora") == [True]


def test_a_person_another_item_has_is_not_archived(app: Connection) -> None:
    result = send(app, "Nora me debe 70 soles")
    other = send(app, "debo 20 soles a Nora", 2)

    assert remove(app, result, "person") == "removed"

    assert people_named(app, "Nora") == [False]
    assert stored(app, other.item_id)["people"] == [("Nora", "counterparty")]


def test_undoing_a_saved_turn_partner_ends_the_turn(app: Connection) -> None:
    result = send(app, "esta semana me toca la basura, la próxima a Pia")

    assert remove(app, result, "person") == "removed"

    assert statuses(app, result)["turn"] == "removed"
    assert not {"turn", "people"} & set(stored(app, result.item_id))
    assert people_named(app, "Pia") == [True]


def test_the_money_and_then_the_person_are_both_undone(app: Connection) -> None:
    result = send(app, "Nora me debe 70 soles")

    assert remove(app, result, "money") == "removed"
    assert remove(app, result, "person") == "removed"

    assert money(app, result.item_id) is None
    assert people_named(app, "Nora") == [True]


@pytest.mark.parametrize("name", ["Nora", "Ana"])
def test_a_counterparty_of_a_record_with_entries_stays(app: Connection, name: str) -> None:
    result = send(app, f"{name} me debe 70 soles")
    capture.confirm_part(app, USER_A, part_of(result, "amount"), AT)

    assert remove(app, result, "person") == "applied"

    assert stored(app, result.item_id)["people"] == [(name, "counterparty")]
    assert people_named(app, name) == [False]


def test_a_second_tap_on_a_saved_person_changes_nothing(app: Connection) -> None:
    result = send(app, "Nora me debe 70 soles")
    remove(app, result, "person")
    [entry] = lists.match(app, USER_A, "person", "Nora", archived=True)
    lists.restore(app, USER_A, "person", entry)

    assert remove(app, result, "person") == "removed"

    assert people_named(app, "Nora") == [False]


def test_the_next_message_restores_an_undone_person(app: Connection) -> None:
    remove(app, send(app, "Nora me debe 70 soles"), "person")

    send(app, "debo 20 soles a Nora", 2)

    assert people_named(app, "Nora") == [False]
