"""What capture answers and offers to a key that may not see private items (spec-api.md section 5)."""

import uuid
from collections.abc import Iterator
from decimal import Decimal

import psycopg
import pytest
from psycopg import Connection

from brain import actions, capture, follow_up, items, ledger, lists, parse
from brain.errors import PrivateRefused
from conftest import USER_A, connect
from seed import SEEDS
from test_capture_money import AT, pay_item, rows, title


@pytest.fixture
def app(fresh_database: str) -> Iterator[Connection]:
    with psycopg.connect(fresh_database) as conn:
        SEEDS["app_user"](conn, USER_A)
    with connect(fresh_database, "app") as conn:
        lists.seed_categories(conn, USER_A, AT)
        yield conn


def person(conn: Connection, name: str, *, public: bool = True) -> uuid.UUID:
    """A person, whom a public item with no money uses when `public`."""
    person_id = lists.add(conn, USER_A, "person", name)
    if public:
        items.create(conn, USER_A, AT, "Saludar", people=[(person_id, "with")])
    return person_id


def money(conn: Connection, person_id: uuid.UUID, direction: str, amount: str | None, **fields: object) -> uuid.UUID:
    item_id = items.create(conn, USER_A, AT, "Cuenta", people=[(person_id, "counterparty")], **fields).item_id
    ledger.set_money(conn, USER_A, item_id, AT, direction, "PEN")
    if amount:
        ledger.record(conn, USER_A, item_id, AT, "principal", Decimal(amount), f"test:{item_id}")
    return item_id


def send(conn: Connection, message: str, *, see_private: bool = False, message_id: int = 1):
    return capture.capture(conn, USER_A, AT, message, "telegram", message_id, see_private=see_private)


def kinds(result) -> set[str]:
    return {part.kind for part in result.parts}


@pytest.mark.parametrize(
    ("question", "direction"), [("¿cuánto me debe Ana?", "owed"), ("¿cuánto debo?", "owe")], ids=["person", "totals"]
)
def test_an_answer_does_not_count_a_private_debt(app: Connection, question: str, direction: str) -> None:
    ana = person(app, "Ana")
    money(app, ana, direction, "80")
    money(app, ana, direction, "30", is_private=True)
    money(app, ana, direction, None, is_private=True)

    assert [row.amount for row in send(app, question).rows] == [Decimal(80)]
    assert [row.amount for row in send(app, question, see_private=True).rows] == [Decimal(110), None]


def test_a_person_only_private_items_use_is_no_one(app: Connection) -> None:
    money(app, person(app, "Rosa", public=False), "owed", "30", is_private=True)

    assert send(app, "¿cuánto me debe Rosa?").kind == "no_one"
    assert send(app, "¿cuánto me debe Rosa?", see_private=True).kind == "balance"


def test_a_payment_offers_no_private_item(app: Connection) -> None:
    item_id = money(app, person(app, "Ana"), "owed", "80", is_private=True)

    seeing = send(app, "Ana me pagó 50", see_private=True, message_id=2)
    blind = send(app, "Ana me pagó 50")

    assert [each["item_id"] for each in seeing.parts[0].value["items"]] == [str(item_id)]
    assert isinstance(blind, capture.Captured)
    assert kinds(blind) == {"payment_new"}  # Ana is visible, so recording it anew is offered


def test_a_payment_of_a_hidden_name_offers_nothing(app: Connection) -> None:
    money(app, person(app, "Rosa", public=False), "owed", "80", is_private=True)

    result = send(app, "Rosa me pagó 50")

    assert result.parts == ()
    assert title(app, result.item_id) == "Rosa me pagó 50"


def test_a_hidden_name_is_not_offered_as_a_new_person(app: Connection) -> None:
    rosa = person(app, "Rosa", public=False)
    items.create(app, USER_A, AT, "Secreto", is_private=True, people=[(rosa, "with")])

    result = send(app, "Rosa me debe 80 soles")

    assert not kinds(result) & {"person", "new_person"}
    assert "Rosa" in title(app, result.item_id)
    assert kinds(send(app, "Rosa me debe 90 soles", see_private=True, message_id=2)) >= {"person"}


def test_a_deposit_is_not_offered_on_a_private_item(app: Connection) -> None:
    item_id = money(app, person(app, "mamá"), "held", "500", is_private=True)

    seeing = send(app, "guardé 200 soles de mamá", see_private=True, message_id=2)
    blind = send(app, "guardé 200 soles de mamá")

    assert [(part.kind, part.item_id) for part in seeing.parts] == [("deposit", item_id)]
    assert isinstance(blind, capture.Captured)
    assert "deposit" not in kinds(blind)


def test_a_wait_is_not_set_on_a_private_pay_item(app: Connection) -> None:
    awaited = pay_item(app)
    items.edit(app, USER_A, awaited, AT, is_private=True)

    seeing = send(app, "cuando me paguen comprar zapatos", see_private=True, message_id=2)
    blind = send(app, "cuando me paguen comprar zapatos")

    assert follow_up.rhythm(app, USER_A, seeing.item_id).awaited_id == awaited
    assert follow_up.rhythm(app, USER_A, blind.item_id).awaited_id is None
    assert "pay_item" in kinds(blind) and "wait" not in kinds(blind)


def test_a_private_project_and_category_file_nothing(app: Connection) -> None:
    project = lists.add(app, USER_A, "project", "azotea")
    category = lists.add(app, USER_A, "category", "Cuidado", ["ortodoncista"])
    items.create(app, USER_A, AT, "Secreto", is_private=True, project_id=project, category_id=category)
    message = "llamar al ortodoncista por la azotea"

    blind = send(app, message)
    seeing = send(app, message, see_private=True, message_id=2)

    assert not kinds(blind) & {"project", "category"}
    assert kinds(seeing) >= {"project", "category"}


def nothing_stored(conn: Connection) -> bool:
    return not rows(conn, "SELECT 1 FROM item") and not rows(conn, "SELECT 1 FROM capture_part")


LOCKED = [
    "🔒 cita médica el viernes",
    "privado: cita médica el viernes",
    "mañana 🔒 cita médica",
    "el viernes privado cita médica",
]


@pytest.mark.parametrize("message", LOCKED)
def test_a_private_item_is_not_made(app: Connection, message: str) -> None:
    with pytest.raises(PrivateRefused):
        send(app, message)

    assert nothing_stored(app)
    made = send(app, message, see_private=True)
    assert rows(app, "SELECT is_private FROM item WHERE id = %s", made.item_id) == [(True,)]


def test_a_plain_line_is_made(app: Connection) -> None:
    made = send(app, "cita médica el viernes")

    assert rows(app, "SELECT is_private FROM item WHERE id = %s", made.item_id) == [(False,)]


@pytest.mark.parametrize("message", [*LOCKED, "cita médica 🔒"])
def test_a_failing_rule_stores_no_lock_line(app: Connection, message: str, monkeypatch) -> None:
    def fail(*args: object) -> None:
        raise RuntimeError

    monkeypatch.setattr(parse, "read", fail)

    with pytest.raises(PrivateRefused):
        send(app, message)

    assert nothing_stored(app)
    assert send(app, "cita médica", message_id=2).understood is False


@pytest.mark.parametrize("value", [True, False])
def test_the_private_mark_is_not_changed_without_seeing(value: bool) -> None:
    with pytest.raises(PrivateRefused):
        actions.check_private_change(False, {"is_private": value})

    actions.check_private_change(False, {"title": "x"})
    actions.check_private_change(True, {"is_private": value})
