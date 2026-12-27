"""spec-api.md section 6.2: `POST /v1/capture/parts/{id}` with the actions `confirm` and `remove` (R6)."""

import json
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from functools import partial
from zoneinfo import ZoneInfo

import pytest

from api_client import request
from brain import capture, capture_store, items, ledger, lists
from brain.api import writes
from brain.capture_store import Stored
from brain.db.session import as_user
from brain.parse import Part
from test_api_done import (  # noqa: F401  fixtures
    app,
    assert_answer,
    clock,
    headers,
    post,
    read,
    refused,
)
from test_api_lists import make_key  # noqa: F401  fixture
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures

LIMA = ZoneInfo("America/Lima")


@pytest.fixture
def confirm(app, headers):
    def confirm(part_id, key="tap", see_private=False, **body):
        sent = headers(see_private) | {"content-type": "application/json", "idempotency-key": key}
        content = json.dumps({"action": "confirm"} | body)
        return request(app, "POST", f"/v1/capture/parts/{part_id}", content=content, headers=sent)

    return confirm


@pytest.fixture
def remove(confirm):
    return partial(confirm, action="remove")


@pytest.fixture
def captured(conn, user):
    """The offered part of a kind that the bot's capture of a text makes."""
    messages = iter(range(1, 100))

    def captured(text, kind) -> Stored:
        made = capture.capture(conn, user, NOW, text, "telegram", next(messages))
        [part] = [each for each in made.parts if each.kind == kind]
        return part

    return captured


def person(conn, user, name="Ana"):
    """A person a public item uses, so that a key that sees no private item knows the name."""
    person_id = lists.add(conn, user, "person", name)
    items.create(conn, user, NOW, "Saludar", people=[(person_id, "with")])
    return person_id


def debt(conn, user, person_id, direction="owed", amount=80, **fields):
    item_id = items.create(conn, user, NOW, "Cuenta", people=[(person_id, "counterparty")], **fields).item_id
    ledger.set_money(conn, user, item_id, NOW, direction, "PEN")
    ledger.record(conn, user, item_id, NOW, "principal", Decimal(amount), f"test:{item_id}")
    return item_id


def entries(admin, item_id):
    query = "SELECT entry_type, amount FROM ledger_entry WHERE item_id = %s ORDER BY entry_type, amount"
    return admin.execute(query, [item_id]).fetchall()


def state(admin, item_id):
    return admin.execute("SELECT state FROM item WHERE id = %s", [item_id]).fetchone()[0]


def status(response):
    return (response.status_code, response.json()["part"]["status"])


def test_a_currency_is_picked(captured, confirm, admin):
    part = captured("pagarle 900 dólares a Ana", "amount")

    response = confirm(part.id, choice="PEN")

    assert status(response) == (200, "confirmed")
    query = "SELECT amount, currency FROM ledger_entry WHERE item_id = %s"
    assert admin.execute(query, [part.item_id]).fetchall() == [(900, "PEN")]


def test_a_payment_is_recorded_on_the_item_picked_once(conn, user, captured, confirm, admin):
    ana = person(conn, user)
    first, second = debt(conn, user, ana), debt(conn, user, ana)
    part = captured("Ana me pagó 50", "payment")

    response = confirm(part.id, choice=str(second))
    again = confirm(part.id, choice=str(second))

    assert status(response) == (200, "confirmed")
    assert_answer(again, 200, response.json())
    assert entries(admin, second) == [("principal", 80), ("repayment", 50)]
    assert entries(admin, first) == [("principal", 80)]
    assert "completion_id" not in response.json()


@pytest.mark.parametrize(
    ("above", "written"),
    [
        ("rest", [("principal", 80), ("repayment", 80)]),
        ("raise", [("adjustment_up", 20), ("principal", 80), ("repayment", 100)]),
    ],
)
def test_a_payment_above_the_balance(conn, user, captured, confirm, admin, above, written):
    item_id = debt(conn, user, person(conn, user))
    part = captured("Ana me pagó 100", "payment")

    asked = confirm(part.id, choice=str(item_id))
    response = confirm(part.id, key="two", choice=str(item_id), above=above, seen=1)

    assert_answer(asked, 409, refused("above_balance", left="80.0000", currency="PEN"))
    assert status(response) == (200, "confirmed")
    assert entries(admin, item_id) == written


def test_a_choice_above_the_balance_without_what_was_seen_is_refused(conn, user, captured, confirm, admin):
    item_id = debt(conn, user, person(conn, user))
    part = captured("Ana me pagó 100", "payment")

    assert_answer(confirm(part.id, choice=str(item_id), above="rest"), 422, {"error": "invalid"})
    assert entries(admin, item_id) == [("principal", 80)]


def test_a_name_of_several_people_is_asked_and_then_picked(conn, user, captured, confirm):
    part = captured("almorzar con Carla", "new_person")
    both = [str(lists.add(conn, user, "person", name, ["Carla"])) for name in ("Carla A", "Carla B")]

    asked = confirm(part.id)
    picked = confirm(part.id, key="two", choice=both[0])

    assert asked.status_code == 409 and asked.json()["reason"] == "several_people"
    assert sorted(asked.json()["people"]) == sorted(both)
    assert status(picked) == (200, "confirmed")


def test_a_new_person_is_added_and_linked_once(captured, confirm, admin, user):
    part = captured("almorzar con Carla", "new_person")

    first = confirm(part.id)
    again = confirm(part.id)

    assert status(first) == (200, "confirmed")
    assert_answer(again, 200, first.json())
    people = admin.execute("SELECT count(*) FROM person WHERE user_id = %s AND name = 'Carla'", [user]).fetchone()[0]
    links = admin.execute("SELECT count(*) FROM item_person WHERE item_id = %s", [part.item_id]).fetchone()[0]
    assert (people, links) == (1, 1)


def test_a_payment_that_closes_its_item_is_undone_with_the_answers_ids(conn, user, captured, confirm, post, admin):
    item_id = debt(conn, user, person(conn, user))
    part = captured("Ana me pagó 80", "payment")

    response = confirm(part.id, choice=str(item_id))
    paid = response.json()

    assert (paid["item_id"], state(admin, item_id)) == (str(item_id), "done")
    undone = post(item_id, "undo-done", "undo", completion_id=paid["completion_id"])
    assert (undone.status_code, state(admin, item_id)) == (200, "open")
    again = confirm(part.id, choice=str(item_id))
    assert (again.json()["item_id"], again.json()["completion_id"]) == (paid["item_id"], paid["completion_id"])

    admin.execute("UPDATE item SET is_private = true WHERE id = %s", [item_id])
    hidden = confirm(part.id, choice=str(item_id))

    assert "item_id" not in hidden.json() and "completion_id" not in hidden.json()


@pytest.mark.parametrize("see_private", [False, True])
def test_a_second_held_record_is_refused(conn, user, confirm, see_private):
    ana = person(conn, user)
    held = debt(conn, user, ana, "held", is_private=True)
    item_id = items.create(conn, user, NOW, "Guardado", people=[(ana, "counterparty")]).item_id
    with as_user(conn, user):
        offered = [(Part("direction", {"currency": "PEN"}), capture.OFFERED)]
        [part] = capture_store.add_in(conn, user, NOW, "telegram:9:0", item_id, offered)

    response = confirm(part.id, see_private=see_private, choice="held")

    assert_answer(response, 409, refused("held_open", item_id=str(held) if see_private else None))


def test_a_time_swap_takes_the_time_said(captured, confirm, admin):
    part = captured("llamar a Ana a las 8", "date")
    wanted = datetime.fromisoformat(part.value["other"]).astimezone(LIMA)

    without = confirm(part.id)
    response = confirm(part.id, key="two", choice=f"{wanted:%H%M}")

    assert_answer(without, 422, {"error": "invalid"})
    assert response.status_code == 200
    query = "SELECT at FROM item_date WHERE item_id = %s"
    assert admin.execute(query, [part.item_id]).fetchone()[0] == wanted


def test_a_private_item_chosen_is_not_found(conn, user, captured, confirm, admin):
    ana = person(conn, user)
    public = debt(conn, user, ana)
    part = captured("Ana me pagó 50", "payment")
    hidden = debt(conn, user, ana, is_private=True)

    assert_answer(confirm(part.id, choice=str(hidden)), 404, {"error": "not_found"})
    assert entries(admin, public) == [("principal", 80)]


def test_a_part_on_a_private_item_is_not_found(captured, confirm, admin):
    part = captured("almorzar con Carla", "new_person")
    admin.execute("UPDATE item SET is_private = true WHERE id = %s", [part.item_id])

    assert_answer(confirm(part.id), 404, {"error": "not_found"})


def test_a_day_of_return_is_a_day_of_a_request(captured, confirm, admin, user):
    part = captured("viajo el 31", "trip")
    early = writes.FIRST_DAY - timedelta(days=1)

    assert_answer(confirm(part.id, choice=early.isoformat()), 422, {"error": "invalid"})
    response = confirm(part.id, key="two", choice=(NOW.date() + timedelta(days=60)).isoformat())

    assert status(response) == (200, "confirmed")
    assert admin.execute("SELECT count(*) FROM trip WHERE user_id = %s", [user]).fetchone()[0] == 1


@pytest.mark.parametrize("body", [{"choice": True}, {"above": "all", "seen": 1}, {"choice": 1.5}])
def test_a_confirm_out_of_form_changes_nothing(captured, confirm, admin, body):
    part = captured("almorzar con Carla", "new_person")

    assert_answer(confirm(part.id, **body), 422, {"error": "invalid"})
    assert admin.execute("SELECT status FROM capture_part WHERE id = %s", [part.id]).fetchone()[0] == "offered"


def test_a_missing_part_is_not_found(user, confirm):
    assert_answer(confirm(uuid.uuid4()), 404, {"error": "not_found"})


@pytest.mark.parametrize(
    ("text", "kind", "column", "value"),
    [
        ("escribir a mamá", "person", "SELECT count(*) FROM item_person WHERE item_id = %s", 0),
        ("comprar arena", "category", "SELECT category_id FROM item WHERE id = %s", None),
        ("pagarle 900 dólares a Ana", "money", "SELECT count(*) FROM money WHERE item_id = %s", 0),
    ],
)
def test_an_applied_part_is_taken_back(conn, user, captured, remove, admin, text, kind, column, value):
    lists.seed_categories(conn, user, NOW)
    lists.add(conn, user, "person", "mamá")
    lists.add(conn, user, "person", "Ana")
    part = captured(text, kind)
    assert part.status == capture.APPLIED

    response = remove(part.id, see_private=True)
    again = remove(part.id, see_private=True)

    assert status(response) == (200, "removed")
    assert_answer(again, 200, response.json())
    assert admin.execute(column, [part.item_id]).fetchone()[0] == value


def test_a_lock_is_not_removed_without_see_private(captured, remove, admin):
    part = captured("🔒 comprar arena", "lock")

    assert_answer(remove(part.id), 404, {"error": "not_found"})
    admin.execute("UPDATE item SET is_private = false WHERE id = %s", [part.item_id])
    assert_answer(remove(part.id), 403, {"error": "forbidden"})


def test_a_removal_of_a_part_of_a_private_item_is_not_found(captured, remove, admin):
    part = captured("comprar arena urgente", "urgent")
    admin.execute("UPDATE item SET is_private = true WHERE id = %s", [part.item_id])

    assert_answer(remove(part.id), 404, {"error": "not_found"})
    assert admin.execute("SELECT urgent FROM item WHERE id = %s", [part.item_id]).fetchone()[0]


def test_a_value_changed_since_stays(conn, user, captured, remove, admin):
    part = captured("comprar arena urgente", "urgent")
    items.edit(conn, user, part.item_id, NOW, urgent=False)

    assert status(remove(part.id)) == (200, "applied")
    assert admin.execute("SELECT urgent FROM item WHERE id = %s", [part.item_id]).fetchone()[0] is False


def test_a_repeated_removal_does_not_show_what_became_hidden(conn, user, captured, remove, admin):
    ana = person(conn, user)
    part = captured("escribir a Ana", "person")

    first = remove(part.id)
    admin.execute("UPDATE item SET is_private = true WHERE user_id = %s AND id <> %s", [user, part.item_id])
    again = remove(part.id)

    assert first.json()["part"]["value"]["people"] == [str(ana)]
    assert_answer(again, 200, {"part": {"id": str(part.id), "status": "removed"}})


@pytest.mark.parametrize("body", [{"choice": "PEN"}, {"above": "rest", "seen": 1}, {"seen": 1}, {"choice": None}])
def test_a_removal_takes_no_choice(captured, remove, admin, body):
    part = captured("comprar arena urgente", "urgent")

    assert_answer(remove(part.id, **body), 422, {"error": "invalid"})
    assert admin.execute("SELECT status FROM capture_part WHERE id = %s", [part.id]).fetchone()[0] == "applied"


def test_a_swap_of_a_time_changed_since_is_refused(conn, user, captured, confirm, admin):
    part = captured("llamar a Ana a las 8", "date")
    wanted = datetime.fromisoformat(part.value["other"]).astimezone(LIMA)
    items.set_date(conn, user, part.item_id, NOW, part.value["role"], items.At(wanted + timedelta(days=1)))

    assert_answer(confirm(part.id, choice=f"{wanted:%H%M}"), 409, refused("changed"))


def test_a_balance_seen_without_a_choice_above_it_is_refused(conn, user, captured, confirm, admin):
    item_id = debt(conn, user, person(conn, user))
    part = captured("Ana me pagó 50", "payment")

    assert_answer(confirm(part.id, choice=str(item_id), seen=1), 422, {"error": "invalid"})
    assert entries(admin, item_id) == [("principal", 80)]


@pytest.mark.parametrize("choice", ["", 0])
def test_an_empty_currency_records_nothing(captured, confirm, admin, choice):
    part = captured("pagarle 900 dólares a Ana", "amount")

    assert_answer(confirm(part.id, choice=choice), 422, {"error": "invalid"})
    assert entries(admin, part.item_id) == []


def test_a_part_that_takes_no_choice_refuses_one(conn, user, confirm):
    item_id = items.create(conn, user, NOW, "Viaje").item_id
    with as_user(conn, user):
        offered = [(Part("timezone", {"zone": "America/Bogota"}), capture.OFFERED)]
        [part] = capture_store.add_in(conn, user, NOW, "telegram:9:0", item_id, offered)

    assert_answer(confirm(part.id, choice="PEN"), 422, {"error": "invalid"})
    assert status(confirm(part.id, key="two")) == (200, "confirmed")


def test_the_pay_item_is_made_from_a_day_of_the_month(captured, confirm, admin):
    part = captured("cuando me paguen comprar zapatos", "pay_item")

    assert status(confirm(part.id, choice=30)) == (200, "confirmed")
    query = "SELECT waits_for_item_id FROM follow_up WHERE item_id = %s"
    assert admin.execute(query, [part.item_id]).fetchone()[0] is not None


def test_a_payment_of_a_new_debt_is_undone_with_the_answers_ids(captured, confirm, post, admin):
    part = captured("le pagué 50 a Carla", "payment_new")

    paid = confirm(part.id).json()

    assert (paid["item_id"], state(admin, part.item_id)) == (str(part.item_id), "done")
    undone = post(part.item_id, "undo-done", "undo", completion_id=paid["completion_id"])
    assert (undone.status_code, state(admin, part.item_id)) == (200, "open")


@pytest.mark.parametrize(
    ("text", "kind"), [("le pagué 50 a Carla", "payment_new"), ("almorzar con Carla", "new_person")]
)
@pytest.mark.parametrize("known", [False, True])
@pytest.mark.parametrize("see_private", [False, True])
def test_a_choice_of_someone_not_named_records_nothing(
    conn, user, captured, confirm, admin, text, kind, known, see_private
):
    part = captured(text, kind)
    other = person(conn, user, "Luis")
    carla = person(conn, user, "Carla") if known else None

    wrong = confirm(part.id, see_private=see_private, choice=str(other))

    assert_answer(wrong, 422, {"error": "invalid"})
    assert entries(admin, part.item_id) == []
    linked = "SELECT count(*) FROM item_person WHERE item_id = %s"
    assert admin.execute(linked, [part.item_id]).fetchone()[0] == 0
    right = {"choice": str(carla)} if known else {}
    assert status(confirm(part.id, key="two", see_private=see_private, **right)) == (200, "confirmed")


def test_only_a_pay_item_is_waited_for(conn, user, captured, confirm, admin):
    first = captured("cuando me paguen comprar zapatos", "pay_item")
    second = captured("cuando me paguen comprar medias", "pay_item")
    other = items.create(conn, user, NOW, "Regar").item_id
    waits = "SELECT waits_for_item_id FROM follow_up WHERE item_id = %s"

    assert_answer(confirm(second.id, choice=str(other)), 422, {"error": "invalid"})
    assert status(confirm(first.id, key="two", choice=30)) == (200, "confirmed")
    pay = admin.execute(waits, [first.item_id]).fetchone()[0]
    assert status(confirm(second.id, key="three", choice=str(pay))) == (200, "confirmed")
    assert admin.execute(waits, [second.item_id]).fetchone()[0] == pay
