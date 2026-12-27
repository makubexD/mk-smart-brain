"""spec-api.md sections 5 and 6: `/v1/items/{id}` and its history."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest

import private_data
from brain import follow_up, items, ledger, lists, states
from seed import SEEDS
from test_api_lists import app, call, make_key  # noqa: F401  fixtures
from test_messages import NOW, admin, conn, no_holidays, user  # noqa: F401  fixtures

TODAY = NOW.date()
MISSING = {"error": "not_found"}


def create(conn, user, title="Pagar luz", due=None, **fields):
    dates = {"due": items.Day(due, due)} if due else None
    return items.create(conn, user, NOW, title, dates=dates, **fields).item_id


def with_money(conn, user, item_id, amount="100"):
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    ledger.record(conn, user, item_id, NOW, "principal", Decimal(amount), f"test:{item_id}")


def answered(response):
    assert response.status_code == 200, response.json()
    return response.json()


def test_a_plain_item(conn, user, call):
    item_id = create(conn, user, due=TODAY - timedelta(days=1), note="En el banco")

    found = answered(call(f"items/{item_id}"))

    assert (found["id"], found["title"], found["note"]) == (str(item_id), "Pagar luz", "En el banco")
    assert (found["overdue"], found["money"], found["links"], found["people"]) == (True, None, [], [])
    assert (found["repeat"], found["pace"], found["turns"], found["waits_for"]) == (None, None, None, None)
    assert found["unpaid_dates"] == []
    assert found["next_reminder"] is not None
    assert "tomorrow" in found["snooze_choices"]
    assert found["version"]


def test_money_is_given_as_decimal_strings(conn, user, call):
    item_id = create(conn, user)
    with_money(conn, user, item_id, "100.50")

    money = answered(call(f"items/{item_id}"))["money"]
    history = answered(call(f"items/{item_id}/history"))

    assert money == {
        "direction": "owe",
        "currency": "PEN",
        "outstanding": "100.5000",
        "missing": False,
        "agreed_total": None,
        "left_to_pay": None,
        "usual_amount": None,
        "revision": 1,
    }
    [entry] = history["items"]
    assert (entry["type"], entry["amount"], entry["currency"]) == ("principal", "100.5000", "PEN")
    assert (entry["reversed"], entry["reverses_entry_id"]) == (False, None)
    assert history["total"] == 1


def test_money_with_no_amount_has_no_outstanding(conn, user, call):
    item_id = create(conn, user)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")

    money = answered(call(f"items/{item_id}"))["money"]

    assert (money["outstanding"], money["missing"]) == (None, True)


def test_the_history_is_paged(conn, user, call):
    item_id = create(conn, user)
    with_money(conn, user, item_id)
    ledger.record(conn, user, item_id, NOW + timedelta(minutes=1), "repayment", Decimal(10), "test:paid")

    history = answered(call(f"items/{item_id}/history", limit=1, offset=1))

    assert [entry["type"] for entry in history["items"]] == ["repayment"]
    assert history["total"] == 2


def test_a_repeating_bill_has_its_unpaid_dates(conn, user, call):
    item_id = create(conn, user, due=TODAY - timedelta(days=40))
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    follow_up.set_repeat(conn, user, item_id, NOW, 1, "month")

    found = answered(call(f"items/{item_id}"))

    owed = follow_up.owed(conn, user, item_id, NOW)
    assert len(owed) > 1
    assert found["unpaid_dates"] == [day.isoformat() for day in owed]
    assert found["repeat"] == {"every": 1, "unit": "month", "up_to": None, "from": "date"}


def test_a_closed_item_has_no_reminder_to_tell(conn, user, call):
    item_id = create(conn, user, due=TODAY)
    states.drop(conn, user, item_id, NOW)

    found = answered(call(f"items/{item_id}"))

    assert (found["next_reminder"], found["snooze_choices"], found["unpaid_dates"]) == (None, [], [])


def test_people_have_their_name_and_contact_links(conn, user, call):
    person = lists.add(conn, user, "person", "Ana")
    lists.edit_person(conn, user, person, phone="987654321", telegram_username="anaperez")
    item_id = create(conn, user, people=[(person, "with")])
    private = create(conn, user, "Secreto", is_private=True, people=[(person, "with")])

    [found] = answered(call(f"items/{item_id}"))["people"]
    [hidden] = answered(call(f"items/{private}", see_private=True))["people"]

    assert (found["id"], found["role"], found["name"]) == (str(person), "with", "Ana")
    assert [link["kind"] for link in found["links"]] == ["whatsapp", "telegram"]
    assert found["links"][0]["url"].startswith("https://wa.me/51987654321?text=")
    assert "Pagar" in found["links"][0]["url"]
    assert all(link["url"].endswith("?text=") for link in hidden["links"])


def test_a_linked_and_an_awaited_private_item_are_left_out(conn, user, call):
    data = private_data.make(conn, user, NOW)

    shown = answered(call(f"items/{data.shown.item}"))
    waiting = answered(call(f"items/{data.waiting}"))

    assert shown["links"] == []
    assert waiting["waits_for"] is None
    assert str(data.hidden.item) not in str([shown, waiting])
    seen = answered(call(f"items/{data.shown.item}", see_private=True))
    assert [link["id"] for link in seen["links"]] == [str(data.hidden.item)]
    assert answered(call(f"items/{data.waiting}", see_private=True))["waits_for"] == str(data.hidden.item)


def test_the_open_items_that_name_it_are_mentions(conn, user, call):
    item_id = create(conn, user, "Renovar DNI")
    public = create(conn, user, "Foto", note="Para renovar DNI")
    private = create(conn, user, "Cita", note="Renovar DNI", is_private=True)

    assert answered(call(f"items/{item_id}"))["mentions"] == [str(public)]
    assert set(answered(call(f"items/{item_id}", see_private=True))["mentions"]) == {str(public), str(private)}


@pytest.mark.parametrize("path", ["items/{}", "items/{}/history"])
def test_an_item_the_key_cannot_see_is_not_found(admin, conn, user, call, path):
    other = uuid.uuid4()
    SEEDS["app_user"](admin, other)
    theirs = create(conn, other, "Suyo")
    hidden = create(conn, user, "Secreto", is_private=True)
    hidden_money = create(conn, user, "Secreto con plata", is_private=True)
    with_money(conn, user, hidden_money)

    for item_id in (uuid.uuid4(), theirs, hidden, hidden_money):
        answer = call(path.format(item_id))
        assert (answer.status_code, answer.json()) == (404, MISSING)


def test_the_history_of_an_item_without_money_is_refused(conn, user, call):
    item_id = create(conn, user)

    answer = call(f"items/{item_id}/history")

    assert (answer.status_code, answer.json()) == (409, {"error": "refused"})


def test_a_bad_id_cannot_be_accepted(call):
    assert call("items/casa").status_code == 422
