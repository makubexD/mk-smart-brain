"""spec-api.md section 6.2: `POST /v1/capture` (R5, R6, R9)."""

import json
import logging
from datetime import timedelta
from decimal import Decimal

import pytest

from api_client import request
from brain import capture, items, ledger, lists
from test_api_done import (  # noqa: F401  fixtures
    app,
    assert_answer,
    clock,
    headers,
    read,
    refused,
)
from test_api_lists import make_key  # noqa: F401  fixture
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures


@pytest.fixture
def send(app, headers):
    def send(text, key="one", see_private=False):
        sent = headers(see_private) | {"content-type": "application/json", "idempotency-key": key}
        return request(app, "POST", "/v1/capture", content=json.dumps({"text": text}), headers=sent)

    return send


def count(admin, user, table):
    query = f"SELECT count(*) FROM {table} WHERE user_id = %s"  # noqa: S608  a table named by a test
    return admin.execute(query, [user]).fetchone()[0]


def owing_item(conn, user):
    ana = lists.add(conn, user, "person", "Ana")
    item_id = items.create(conn, user, NOW, "Cuenta", people=[(ana, "counterparty")]).item_id
    ledger.set_money(conn, user, item_id, NOW, "owed", "PEN")
    ledger.record(conn, user, item_id, NOW, "principal", Decimal(80), f"test:{item_id}")
    return item_id


def test_a_text_makes_the_item_the_bot_would_make(conn, user, send, read):
    response = send("pagar la luz mañana")

    made = response.json()
    assert (response.status_code, made["kind"], made["not_recorded"]) == (200, "item", [])
    found = read(made["item_id"])
    bot_made = capture.capture(conn, user, NOW, "pagar la luz mañana", "telegram", 1)
    expected = read(bot_made.item_id)
    assert (found["title"], found["dates"]) == (expected["title"], expected["dates"])
    assert made["version"] == found["version"]
    assert [(part["kind"], part["status"], part["item_id"]) for part in made["parts"]] == [
        (part.kind, part.status, made["item_id"]) for part in bot_made.parts
    ]


def test_a_question_is_answered(conn, user, send, admin):
    owing_item(conn, user)

    response = send("¿cuánto me debe Ana?")

    answered = response.json()
    assert (response.status_code, answered["kind"], answered["answer"]) == (200, "answer", "balance")
    assert [(row["amount"], row["currency"]) for row in answered["rows"]] == [("80.0000", "PEN")]


def test_a_payment_is_offered(conn, user, send, admin):
    item_id = owing_item(conn, user)

    first = send("Ana me pagó 50")
    again = send("Ana me pagó 50")

    offered = first.json()
    assert (first.status_code, offered["kind"]) == (200, "offer")
    [part] = offered["parts"]
    assert (part["kind"], part["status"]) == ("payment", "offered")
    assert [each["item_id"] for each in part["value"]["items"]] == [str(item_id)]
    assert_answer(again, 200, offered)
    assert count(admin, user, "capture_part") == 1


def test_a_lock_without_seeing_private_items_stores_nothing(user, send, admin):
    assert_answer(send("🔒 cita médica el viernes"), 403, {"error": "forbidden"})

    assert [count(admin, user, table) for table in ("item", "capture_part", "api_request")] == [0, 0, 0]


def test_the_same_key_twice_makes_one_item_and_no_person(user, send, admin):
    first = send("almorzar con Carla")
    again = send("almorzar con Carla")

    assert_answer(again, 200, first.json())
    assert [part["kind"] for part in first.json()["parts"]].count("new_person") == 1
    assert [count(admin, user, table) for table in ("item", "person")] == [1, 0]
    assert count(admin, user, "capture_part") == len(first.json()["parts"])


def test_what_was_not_recorded_is_told_again(conn, user, send):
    ana = lists.add(conn, user, "person", "Ana")
    held = items.create(conn, user, NOW, "Guardado", people=[(ana, "counterparty")], is_private=True).item_id
    ledger.set_money(conn, user, held, NOW, "held", "PEN")
    items.create(conn, user, NOW, "Saludar", people=[(ana, "with")])  # so that the key knows the name

    first = send("tengo 100 soles de Ana")
    again = send("tengo 100 soles de Ana")

    assert "money" in first.json()["not_recorded"]
    assert_answer(again, 200, first.json())


def test_an_item_made_private_since_is_not_found(user, send, admin):
    made = send("comprar arena").json()
    admin.execute("UPDATE item SET is_private = true WHERE id = %s", [made["item_id"]])

    assert_answer(send("comprar arena"), 404, {"error": "not_found"})


def test_a_forgotten_request_does_not_run_again(user, send, clock, admin):
    send("comprar arena")
    clock.advance(timedelta(days=31))
    send("comprar pan", key="two")  # the write that forgets the first

    assert_answer(send("comprar arena"), 409, refused("key_reused"))
    assert count(admin, user, "item") == 2


def test_no_log_holds_the_text(user, send, caplog):
    caplog.set_level(logging.DEBUG)

    send("llamar al banco secreto")
    send("🔒 secreto médico", key="two")

    own = [record for record in caplog.records if not record.name.startswith(("httpx", "httpcore"))]
    assert "secreto" not in "\n".join(logging.Formatter().format(record) for record in own)
