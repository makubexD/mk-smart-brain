from datetime import UTC, datetime

import psycopg
import pytest

from brain import prompts
from brain.db.session import as_user
from conftest import USER_A, USER_B, connect
from seed import SEEDS, row_id, seed

AT = datetime(2026, 1, 10, 17, 0, tzinfo=UTC)


@pytest.fixture
def app(fresh_database):
    with psycopg.connect(fresh_database) as conn:
        for user_id in (USER_A, USER_B):
            seed(conn, user_id)
    with connect(fresh_database, "app") as conn:
        yield conn


def find(conn, user_id, message_id):
    with as_user(conn, user_id):
        return prompts.find_in(conn, user_id, message_id)


def test_a_question_is_saved_and_read_back(app):
    refs = {
        "item_id": row_id(USER_A, "item"),
        "part_id": row_id(USER_A, "capture_part"),
        "sent_message_id": row_id(USER_A, "sent_message"),
        "outbox_id": row_id(USER_A, "outbox"),
        "seen": 3,
    }
    with as_user(app, USER_A):
        prompts.add_in(app, USER_A, AT, "50", "amount", **refs)

    found = find(app, USER_A, "50")

    assert (found.kind, found.created_at, found.used_at, found.answer_message_id) == ("amount", AT, None, None)
    assert {name: getattr(found, name) for name in refs} == refs
    with as_user(app, USER_A):
        assert prompts.get_in(app, USER_A, found.id) == found


@pytest.mark.parametrize("subject", ["principal", "occurrence_payment", "agreed_total", "usual_amount"])
def test_a_money_question_is_saved_and_read_back(app, subject):
    with as_user(app, USER_A):
        prompts.add_in(app, USER_A, AT, "50", "money", item_id=row_id(USER_A, "item"), subject=subject)

    found = find(app, USER_A, "50")

    assert (found.kind, found.subject) == ("money", subject)


@pytest.mark.parametrize(
    ("kind", "subject", "seen"),
    [
        ("setting", "list_page_size", None),
        ("zone", None, None),
        ("hours", "sleep", 0b0011111),
        ("days", "off", None),
        ("days", "work", None),
        ("trip_days", None, None),
    ],
)
def test_a_settings_question_is_saved_and_read_back(app, kind, subject, seen):
    with as_user(app, USER_A):
        prompts.add_in(app, USER_A, AT, "50", kind, subject=subject, seen=seen)

    found = find(app, USER_A, "50")

    assert (found.kind, found.subject, found.seen, found.trip_id) == (kind, subject, seen, None)


def test_the_trip_of_a_question_is_read_back(app):
    trip_id = row_id(USER_A, "trip")
    with as_user(app, USER_A):
        prompts.add_in(app, USER_A, AT, "50", "trip_days", trip_id=trip_id)

    assert find(app, USER_A, "50").trip_id == trip_id


def test_the_trip_of_another_user_is_refused(app):
    with pytest.raises(psycopg.errors.ForeignKeyViolation), as_user(app, USER_A):
        prompts.add_in(app, USER_A, AT, "50", "trip_days", trip_id=row_id(USER_B, "trip"))

    assert find(app, USER_A, "50") is None


def test_removing_a_trip_removes_its_questions(app):
    trip_id = row_id(USER_A, "trip")
    with as_user(app, USER_A):
        prompts.add_in(app, USER_A, AT, "50", "trip_days", trip_id=trip_id)
        prompts.add_in(app, USER_A, AT, "51", "trip_days")

        app.execute("DELETE FROM trip WHERE user_id = %s AND id = %s", [USER_A, trip_id])

    assert find(app, USER_A, "50") is None
    assert find(app, USER_A, "51") is not None


def test_an_unknown_id_is_nothing(app):
    assert find(app, USER_A, "999") is None
    with as_user(app, USER_A):
        assert prompts.get_in(app, USER_A, USER_B) is None


def test_use_marks_the_prompt_answered(app):
    with as_user(app, USER_A):
        prompts.add_in(app, USER_A, AT, "50", "trip")
        prompts.use_in(app, USER_A, prompts.find_in(app, USER_A, "50").id, AT, "51")

    found = find(app, USER_A, "50")

    assert (found.used_at, found.answer_message_id) == (AT, "51")


def test_a_message_is_claimed_once(app):
    item_id = row_id(USER_A, "item")
    with as_user(app, USER_A):
        claimed = prompts.claim_in(app, USER_A, AT, "60", item_id)
        assert prompts.claim_in(app, USER_A, AT, "60", item_id) is None
        found = prompts.get_in(app, USER_A, claimed)

    assert (found.kind, found.item_id, found.used_at) == ("handled", item_id, None)


def test_another_user_finds_nothing(app):
    with as_user(app, USER_A):
        claimed = prompts.claim_in(app, USER_A, AT, "60", row_id(USER_A, "item"))

    assert find(app, USER_B, "60") is None
    with as_user(app, USER_B):
        assert prompts.get_in(app, USER_B, claimed) is None


@pytest.mark.parametrize(
    ("kind", "subject"),
    [("kind_of_nothing", None), ("note", "Vista"), ("date", "person with"), ("new_name", ""), ("date", "a" * 33)],
    ids=["unknown kind", "capital", "space", "empty", "too long"],
)
def test_a_bad_kind_or_subject_is_refused(app, kind, subject):
    with pytest.raises(psycopg.errors.CheckViolation), as_user(app, USER_A):
        prompts.add_in(app, USER_A, AT, "50", kind, subject=subject)

    assert find(app, USER_A, "50") is None


def test_another_user_does_not_find_a_question_with_a_subject(app):
    with as_user(app, USER_A):
        prompts.add_in(app, USER_A, AT, "50", "new_name", item_id=row_id(USER_A, "item"), subject="person_with")

    assert find(app, USER_A, "50").subject == "person_with"
    assert find(app, USER_B, "50") is None


def test_the_text_of_a_question_is_not_in_its_repr():
    assert "secreto" not in repr(prompts.Question("title", "secreto"))


def test_the_ticker_cannot_read_prompts(fresh_database):
    with psycopg.connect(fresh_database) as conn:
        SEEDS["app_user"](conn, USER_A)
    with connect(fresh_database, "ticker") as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("SELECT 1 FROM bot_prompt")
