"""The questions an item's view asks, and the view their answers bring (spec-telegram.md section 5)."""

from datetime import date
from decimal import Decimal

import pytest

from brain import callbacks, follow_up, items, ledger, lists, states
from test_answers import chat, prompts_of  # noqa: F401  fixture
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_messages import (  # noqa: F401  `admin` and the like are fixtures
    FRIDAY, LATER, LIMA, NOW, admin, at, conn, create, no_holidays, queue, repeating, user,
)  # fmt: skip
from test_view_taps import BACK, DATE, DONE, DROP, EDIT, MONEY, PLACE, REMIND, SNOOZE, UNDO

DAY = "20 de marzo"


def tap(chat, item_id, action, *values):
    chat.tap(callbacks.pack(callbacks.VIEW_ACT, item_id, action, *values))


def views(chat):
    """The buttons of each message said with a view."""
    return [
        [[button["text"] for button in row] for row in params["reply_markup"]["inline_keyboard"]]
        for method, params in chat.fake.calls
        if method == "sendMessage"
    ]


def follow(admin, item_id):
    query = "SELECT paused_until, snooze_count FROM follow_up WHERE item_id = %s"
    return admin.execute(query, [item_id]).fetchone()


def test_a_date_to_snooze_to_brings_the_view_and_so_does_a_repeat(chat, conn, admin, user):
    item_id = create(conn, user)
    tap(chat, item_id, callbacks.ASK_SNOOZE_DATE, 0)
    [(question, _)] = prompts_of(admin, user)

    chat.write(DAY, to=question)

    assert follow(admin, item_id)[1] == 1
    assert views(chat) == [[[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [UNDO], [BACK]]]
    [said] = [params for method, params in chat.fake.calls if method == "sendMessage"]
    assert said["text"].startswith("Foco")
    assert said["reply_markup"]["inline_keyboard"][-1][0]["callback_data"] == callbacks.pack(callbacks.LIST, *PLACE)

    chat.again()

    assert views(chat) == [[[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [UNDO], [BACK]]]
    assert follow(admin, item_id)[1] == 1


def test_a_new_date_from_keep_or_drop_brings_the_view(chat, conn, admin, user):
    item_id = create(conn, user)
    query = "SELECT first_day FROM item_date WHERE item_id = %s"
    tap(chat, item_id, callbacks.ASK_NEW_DATE, 0, 0)
    [(question, _)] = prompts_of(admin, user)

    chat.write(DAY, to=question)

    assert admin.execute(query, [item_id]).fetchone()[0] == date(2026, 3, 20)
    assert views(chat) == [[[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [BACK]]]
    chat.again()
    assert views(chat) == [[[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [BACK]]]


def test_a_snooze_asked_by_a_reminder_is_answered_as_before(chat, conn, admin, user):
    item_id = create(conn, user)
    chat.tap(callbacks.pack(callbacks.ASK_SNOOZE_DATE, item_id, 0))
    [(question, _)] = prompts_of(admin, user)

    chat.write(DAY, to=question)

    assert chat.said() == ["Pospuesto para vie 20 mar"]


VIEW_LABELS = [[DONE, SNOOZE, DROP], [EDIT, DATE, REMIND, MONEY], [BACK]]
GONE = "Eso ya no aplica"


def asked(chat, admin, user, item_id, action):
    tap(chat, item_id, action)
    return prompts_of(admin, user)[-1][0]


def texts_of(chat):
    return [params["text"] for method, params in chat.fake.calls if method == "sendMessage"]


def content(admin, item_id):
    return admin.execute("SELECT title, note, updated_at FROM item WHERE id = %s", [item_id]).fetchone()


def test_a_title_from_the_view_brings_the_view_and_a_repeat_changes_nothing(chat, conn, admin, user):
    item_id = create(conn, user)
    question = asked(chat, admin, user, item_id, callbacks.ASK_TITLE)

    chat.write("Foco nuevo", to=question)

    [said] = texts_of(chat)
    assert said.startswith("Foco nuevo\n")
    assert views(chat) == [VIEW_LABELS]
    stored = content(admin, item_id)

    chat.again()

    assert (texts_of(chat), content(admin, item_id)) == ([said], stored)


def test_a_note_is_set_and_replaced(chat, conn, admin, user):
    item_id = create(conn, user)

    for note in ("Llevar el recibo", "Pedir factura"):
        chat.write(note, to=asked(chat, admin, user, item_id, callbacks.ASK_NOTE))

        assert content(admin, item_id)[1] == note
        assert f"Nota: {note}" in texts_of(chat)[0]


@pytest.mark.parametrize(
    ("action", "answer"),
    [(callbacks.ASK_NOTE, "   "), (callbacks.ASK_NOTE, "a" * 10_001), (callbacks.ASK_TITLE, "a" * 10_001)],
    ids=["a blank note", "a long note", "a long title"],
)
def test_an_answer_that_cannot_be_kept_is_asked_again(chat, conn, admin, user, action, answer):
    item_id = create(conn, user)
    question = asked(chat, admin, user, item_id, action)

    chat.write(answer, to=question)

    [said] = texts_of(chat)
    assert said.startswith("No entendí.")
    assert content(admin, item_id)[:2] == ("Foco", None)


def test_a_note_for_a_dropped_item_is_gone(chat, conn, admin, user):
    item_id = create(conn, user)
    question = asked(chat, admin, user, item_id, callbacks.ASK_NOTE)
    states.drop(conn, user, item_id, LATER)

    chat.write("Llevar el recibo", to=question)

    assert texts_of(chat) == [GONE]
    assert content(admin, item_id)[1] is None


def named(chat, admin, user, item_id, field, answer):
    """Answer the question «Nuevo…» asks."""
    tap(chat, item_id, callbacks.ASK_NAME, field)
    chat.write(answer, to=prompts_of(admin, user)[-1][0])


def entries_of(admin, user, kind):
    kept = "true" if kind == "category" else "archived_at IS NULL"
    query = f"SELECT name, {kept} FROM {kind} WHERE user_id = %s ORDER BY name"
    return admin.execute(query, [user]).fetchall()


def linked(admin, item_id):
    query = "SELECT person_id, role FROM item_person WHERE item_id = %s"
    return admin.execute(query, [item_id]).fetchall()


@pytest.mark.parametrize(("kind", "field"), [("category", "c"), ("project", "j")])
def test_a_new_category_or_project_is_added_and_taken(chat, conn, admin, user, kind, field):
    item_id = create(conn, user)
    query = f"SELECT c.name FROM item AS i JOIN {kind} AS c ON c.id = i.{kind}_id WHERE i.id = %s"

    named(chat, admin, user, item_id, field, "  Casa   nueva ")

    assert admin.execute(query, [item_id]).fetchone() == ("Casa nueva",)
    assert views(chat) == [VIEW_LABELS]
    chat.again()
    assert views(chat) == [VIEW_LABELS]
    assert [name for name, _ in entries_of(admin, user, kind)] == ["Casa nueva"]


def test_a_word_of_a_category_is_not_its_name(chat, conn, admin, user):
    lists.add(conn, user, "category", "Hogar", ["Luz"])

    named(chat, admin, user, create(conn, user), "c", "Luz")

    assert [name for name, _ in entries_of(admin, user, "category")] == ["Hogar", "Luz"]


@pytest.mark.parametrize("archived", [False, True])
def test_a_name_that_exists_is_taken_and_not_added_twice(chat, conn, admin, user, archived):
    ana = lists.add(conn, user, "person", "Ana")
    if archived:
        lists.archive(conn, user, "person", ana, LATER)
    item_id = create(conn, user)

    named(chat, admin, user, item_id, "w", "ANA")

    assert entries_of(admin, user, "person") == [("Ana", True)]
    assert linked(admin, item_id) == [(ana, "with")]


def test_a_name_of_two_people_offers_them_to_pick(chat, conn, admin, user):
    first = lists.add(conn, user, "person", "Ana Ruiz", ["Ana"])
    second = lists.add(conn, user, "person", "Ana Paz", ["Ana"])
    lists.archive(conn, user, "person", second, LATER)
    item_id = create(conn, user)

    named(chat, admin, user, item_id, "f", "Ana")

    assert texts_of(chat) == ["¿Para cuál?"]
    [buttons] = views(chat)
    assert sorted(buttons[:2]) == [["Ana Paz"], ["Ana Ruiz"]]
    assert linked(admin, item_id) == []

    chat.tap(callbacks.pack(callbacks.VIEW_ACT, item_id, callbacks.SET_NAMED, "f", second))

    assert linked(admin, item_id) == [(second, "for")]
    assert entries_of(admin, user, "person") == [("Ana Paz", True), ("Ana Ruiz", True)]
    assert first != second


def test_a_new_name_replaces_the_counterparty_of_a_money_item(chat, conn, admin, user):
    item_id = create(conn, user)
    ledger.set_money(conn, user, item_id, LATER, "owe", "PEN")
    items.add_person(conn, user, item_id, LATER, lists.add(conn, user, "person", "Ana"), "counterparty")

    named(chat, admin, user, item_id, "o", "Beto")

    query = "SELECT p.name FROM item_person AS ip JOIN person AS p ON p.id = ip.person_id WHERE ip.item_id = %s"
    assert admin.execute(query, [item_id]).fetchall() == [("Beto",)]


@pytest.mark.parametrize("answer", ["   ", "a" * 201])
def test_a_name_that_cannot_be_kept_is_asked_again(chat, conn, admin, user, answer):
    named(chat, admin, user, create(conn, user), "j", answer)

    [said] = texts_of(chat)
    assert said.startswith("No entendí.")
    assert entries_of(admin, user, "project") == []


def test_a_new_name_for_a_dropped_item_is_gone_and_adds_nothing(chat, conn, admin, user):
    item_id = create(conn, user)
    tap(chat, item_id, callbacks.ASK_NAME, "w")
    states.drop(conn, user, item_id, LATER)

    chat.write("Ana", to=prompts_of(admin, user)[-1][0])

    assert texts_of(chat) == [GONE]
    assert entries_of(admin, user, "person") == []


DATE_ROWS = [["Vence", "Es el", "Empieza"], [BACK]]
THURSDAY = date(2026, 3, 5)


def dates(admin, item_id):
    """Each role of the item with its first day and last day, or its local clock time."""
    query = "SELECT role, first_day, last_day, at FROM item_date WHERE item_id = %s"
    return {
        role: at_.astimezone(LIMA) if at_ else (first, last)
        for role, first, last, at_ in admin.execute(query, [item_id])
    }


def answer_date(chat, admin, user, item_id, role, answer):
    """Tap a role's «Cambiar», or the role itself if empty, and answer."""
    tap(chat, item_id, callbacks.ASK_DATE, role)
    chat.write(answer, to=prompts_of(admin, user)[-1][0])


def buttons(chat, item_id, action, *values):
    """The buttons a menu tap leaves under the view."""
    tap(chat, item_id, action, *values)
    edits = [params for method, params in chat.fake.calls if method == "editMessageText"]
    return [[button["text"] for button in row] for row in edits[-1]["reply_markup"]["inline_keyboard"]]


@pytest.mark.parametrize("role", ["due", "start"])
def test_a_date_is_added_changed_and_removed(chat, conn, admin, user, role):
    item_id = create(conn, user)
    assert buttons(chat, item_id, callbacks.DATE_MENU) == DATE_ROWS

    answer_date(chat, admin, user, item_id, role, "20 de marzo")

    assert dates(admin, item_id)[role] == (date(2026, 3, 20), date(2026, 3, 20))
    assert views(chat) == [VIEW_LABELS]
    assert buttons(chat, item_id, callbacks.DATE_ROLE, role) == [["Cambiar", "Quitar"], [BACK]]

    answer_date(chat, admin, user, item_id, role, "25 de marzo")
    assert dates(admin, item_id)[role] == (date(2026, 3, 25), date(2026, 3, 25))

    tap(chat, item_id, callbacks.REMOVE_DATE, role)
    assert set(dates(admin, item_id)) == {"on"}


def test_the_date_that_drives_the_item_moves(chat, conn, admin, user):
    item_id = create(conn, user)

    answer_date(chat, admin, user, item_id, "on", "20 de marzo")

    assert dates(admin, item_id) == {"on": (date(2026, 3, 20), date(2026, 3, 20))}


@pytest.mark.parametrize("role", ["due", "start"])
def test_change_keeps_the_clock_time(chat, conn, admin, user, role):
    item_id = create(conn, user)
    items.set_date(conn, user, item_id, LATER, role, items.At(at(15, day=FRIDAY)))

    answer_date(chat, admin, user, item_id, role, "20 de marzo")

    assert dates(admin, item_id)[role] == at(15, day=date(2026, 3, 20))


@pytest.mark.parametrize("role", ["due", "start"])
def test_change_keeps_the_length_of_a_range(chat, conn, admin, user, role):
    item_id = create(conn, user)
    items.set_date(conn, user, item_id, LATER, role, items.Day(THURSDAY, FRIDAY))

    answer_date(chat, admin, user, item_id, role, "20 de marzo")

    assert dates(admin, item_id)[role] == (date(2026, 3, 20), date(2026, 3, 21))


def test_a_repeating_item_offers_neither_to_remove_its_date_nor_to_add_one_above_it(chat, conn, admin, user):
    item_id = repeating(conn, user)

    assert buttons(chat, item_id, callbacks.DATE_MENU) == [["Es el", "Empieza"], [BACK]]
    assert buttons(chat, item_id, callbacks.DATE_ROLE, "on") == [["Cambiar"], [BACK]]

    tap(chat, item_id, callbacks.REMOVE_DATE, "on")
    tap(chat, item_id, callbacks.ASK_DATE, "due")

    assert set(dates(admin, item_id)) == {"on"}
    assert prompts_of(admin, user) == []


def test_a_repeating_date_moves_inside_its_period_only(chat, conn, admin, user):
    item_id = repeating(conn, user)

    answer_date(chat, admin, user, item_id, "on", "10 de marzo")
    assert dates(admin, item_id)["on"] == (date(2026, 3, 10), date(2026, 3, 10))

    answer_date(chat, admin, user, item_id, "on", "20 de marzo")

    assert texts_of(chat)[-1].startswith("No entendí.")
    assert dates(admin, item_id)["on"] == (date(2026, 3, 10), date(2026, 3, 10))


def test_a_date_answered_after_a_done_on_a_repeating_item_moves_nothing(chat, conn, admin, user):
    item_id = repeating(conn, user)
    tap(chat, item_id, callbacks.ASK_DATE, "on")
    question = prompts_of(admin, user)[-1][0]
    chat.tap(callbacks.pack(callbacks.DONE, item_id, 0))
    stored = dates(admin, item_id)

    chat.write("20 de marzo", to=question)

    assert texts_of(chat) == ["Ya estaba hecho"]
    assert dates(admin, item_id) == stored


def test_a_day_that_cannot_be_read_is_asked_again(chat, conn, admin, user):
    item_id = create(conn, user)

    answer_date(chat, admin, user, item_id, "due", "pronto")

    assert texts_of(chat)[-1].startswith("No entendí.")
    assert set(dates(admin, item_id)) == {"on"}


def test_a_day_before_today_is_taken_and_shows_as_overdue(chat, conn, admin, user):
    item_id = create(conn, user)

    answer_date(chat, admin, user, item_id, "due", "1 de marzo de 2026")

    assert dates(admin, item_id)["due"] == (date(2026, 3, 1), date(2026, 3, 1))
    assert "⚠️" in texts_of(chat)[-1]


def test_removing_a_date_that_is_gone_is_gone(chat, conn, admin, user):
    item_id = create(conn, user)

    tap(chat, item_id, callbacks.REMOVE_DATE, "due")

    assert chat.fake.calls[-1][1]["text"] == GONE


def test_a_date_question_is_gone_once_the_role_is_no_longer_offered(chat, conn, admin, user):
    item_id = create(conn, user)
    question = asked_date(chat, admin, user, item_id, "due")
    follow_up.set_repeat(conn, user, item_id, LATER, 1, "week")

    chat.write("20 de marzo", to=question)

    assert texts_of(chat) == [GONE]
    assert set(dates(admin, item_id)) == {"on"}


def test_a_date_answered_after_a_snooze_moves_nothing(chat, conn, admin, user):
    item_id = create(conn, user)
    question = asked_date(chat, admin, user, item_id, "due")
    admin.execute("UPDATE follow_up SET snooze_revision = snooze_revision + 1 WHERE item_id = %s", [item_id])

    chat.write("20 de marzo", to=question)

    assert texts_of(chat) == [GONE]
    assert set(dates(admin, item_id)) == {"on"}


def held(conn, user, person_id):
    item_id = create(conn, user)
    ledger.set_money(conn, user, item_id, LATER, "held", "PEN")
    ledger.record(conn, user, item_id, LATER, "principal", Decimal(50), f"principal:{item_id}")
    items.add_person(conn, user, item_id, LATER, person_id, "counterparty")
    return item_id


def counterparties(admin, item_id):
    query = "SELECT p.name FROM item_person AS ip JOIN person AS p ON p.id = ip.person_id WHERE ip.item_id = %s"
    return admin.execute(query, [item_id]).fetchall()


def test_a_name_the_ledger_refuses_is_gone_and_changes_nothing(chat, conn, admin, user):
    held(conn, user, lists.add(conn, user, "person", "Ana"))
    item_id = held(conn, user, lists.add(conn, user, "person", "Beto"))

    named(chat, admin, user, item_id, "o", "Ana")

    assert texts_of(chat) == [GONE]
    assert counterparties(admin, item_id) == [("Beto",)]


def test_a_refused_pick_of_an_archived_person_leaves_them_archived(chat, conn, admin, user):
    ana = lists.add(conn, user, "person", "Ana")
    held(conn, user, ana)
    item_id = held(conn, user, lists.add(conn, user, "person", "Beto"))
    admin.execute("UPDATE person SET archived_at = %s WHERE id = %s", [LATER, ana])

    tap(chat, item_id, callbacks.SET_NAMED, "o", ana)

    assert counterparties(admin, item_id) == [("Beto",)]
    assert admin.execute("SELECT archived_at IS NULL FROM person WHERE id = %s", [ana]).fetchone() == (False,)


@pytest.mark.parametrize(
    ("action", "parts", "answer"),
    [
        (callbacks.ASK_NOTE, (), "Llevar el recibo"),
        (callbacks.ASK_NAME, ("j",), "Casa"),
        (callbacks.ASK_DATE, ("on",), "20 de marzo"),
    ],
    ids=["a note", "a name", "a date"],
)
def test_an_answer_marks_the_reminder_for_editing(chat, conn, admin, user, queue, action, parts, answer):
    item_id = create(conn, user)
    queue.send(queue.row(item_id))
    tap(chat, item_id, action, *parts)

    chat.write(answer, to=prompts_of(admin, user)[-1][0])

    assert "editMessageText" in [method for method, _ in chat.fake.calls]


def asked_date(chat, admin, user, item_id, role):
    tap(chat, item_id, callbacks.ASK_DATE, role)
    return prompts_of(admin, user)[-1][0]


def test_a_refused_typed_name_of_an_archived_person_leaves_them_archived(chat, conn, admin, user):
    ana = lists.add(conn, user, "person", "Ana")
    held(conn, user, ana)
    item_id = held(conn, user, lists.add(conn, user, "person", "Beto"))
    admin.execute("UPDATE person SET archived_at = %s WHERE id = %s", [LATER, ana])

    named(chat, admin, user, item_id, "o", "Ana")

    assert texts_of(chat) == [GONE]
    assert admin.execute("SELECT archived_at IS NULL FROM person WHERE id = %s", [ana]).fetchone() == (False,)


def money_item(conn, user_id, direction, amount=50, total=None):
    item_id = create(conn, user_id)
    ledger.set_money(conn, user_id, item_id, NOW, direction, "PEN", total)
    if amount:
        ledger.record(conn, user_id, item_id, NOW, "principal", Decimal(amount), f"principal:{item_id}")
    return item_id


def asked_entry(chat, admin, user, item_id, entry_type):
    tap(chat, item_id, callbacks.ASK_ENTRY, entry_type)
    return prompts_of(admin, user)[-1][0]


def written(admin, item_id):
    """The entries made from a chat."""
    query = "SELECT entry_type, amount FROM ledger_entry WHERE item_id = %s AND request_key LIKE 'tg:entry:%%'"
    return admin.execute(query, [item_id]).fetchall()


def state_of(admin, item_id):
    return admin.execute("SELECT state FROM item WHERE id = %s", [item_id]).fetchone()[0]


@pytest.mark.parametrize(
    "direction, entry_type, what",
    [
        ("owe", "principal", "Debo"),
        ("owe", "repayment", "Pagué"),
        ("owe", "adjustment_up", "Subió"),
        ("owe", "adjustment_down", "Bajó"),
        ("owe", "write_off", "Me perdonaron"),
        ("owed", "principal", "Me deben"),
        ("owed", "repayment", "Me pagaron"),
        ("owed", "write_off", "Perdoné"),
        ("held", "principal", "Guardé"),
        ("held", "repayment", "Devolví"),
        ("advance", "principal", "Adelanté"),
        ("advance", "repayment", "Me devolvieron"),
    ],
)
def test_each_entry_is_asked_and_written(chat, conn, admin, user, direction, entry_type, what):
    item_id = money_item(conn, user, direction)
    question = asked_entry(chat, admin, user, item_id, entry_type)
    assert texts_of(chat) == [f"¿Cuánto? {what} · «Foco»"]

    chat.write("20 soles", to=question)

    assert written(admin, item_id) == [(entry_type, Decimal(20))]
    [said] = texts_of(chat)
    assert said.startswith("Foco\n")


@pytest.mark.parametrize("entry_type", ["repayment", "write_off"])
def test_an_entry_that_settles_the_debt_shows_it_done_with_its_undo(chat, conn, admin, user, entry_type):
    item_id = money_item(conn, user, "owe")
    question = asked_entry(chat, admin, user, item_id, entry_type)

    chat.write("50", to=question)

    assert (state_of(admin, item_id), views(chat)) == ("done", [[[UNDO], [BACK]]])
    completion = admin.execute("SELECT id FROM completion WHERE item_id = %s", [item_id]).fetchone()[0]

    tap(chat, item_id, callbacks.UNDO_DONE, completion)

    assert state_of(admin, item_id) == "open"


def test_held_money_returned_in_full_stays_open(chat, conn, admin, user):
    item_id = money_item(conn, user, "held")

    chat.write("50", to=asked_entry(chat, admin, user, item_id, "repayment"))

    assert (state_of(admin, item_id), written(admin, item_id)) == ("open", [("repayment", Decimal(50))])


def test_an_advance_takes_more_than_its_total(chat, conn, admin, user):
    item_id = money_item(conn, user, "advance", 100, Decimal(100))

    chat.write("30", to=asked_entry(chat, admin, user, item_id, "principal"))

    assert written(admin, item_id) == [("principal", Decimal(30))]


@pytest.mark.parametrize("answer", ["20 dólares", "mucho", "0"], ids=["other currency", "no number", "zero"])
def test_an_answer_that_is_no_amount_of_the_record_is_asked_again(chat, conn, admin, user, answer):
    item_id = money_item(conn, user, "owe")
    question = asked_entry(chat, admin, user, item_id, "repayment")

    chat.write(answer, to=question)

    assert texts_of(chat) == ["No entendí. ¿Cuánto? Pagué · «Foco»"]
    assert written(admin, item_id) == []


def test_the_same_entry_answer_twice_writes_once(chat, conn, admin, user):
    item_id = money_item(conn, user, "owe")
    chat.write("20", to=asked_entry(chat, admin, user, item_id, "repayment"))
    first = texts_of(chat)

    chat.again()

    assert (texts_of(chat), written(admin, item_id)) == (first, [("repayment", Decimal(20))])


def test_an_entry_on_an_item_dropped_since_is_refused(chat, conn, admin, user):
    item_id = money_item(conn, user, "held", 0)
    question = asked_entry(chat, admin, user, item_id, "principal")
    ledger.drop(conn, user, item_id, "drop:1", NOW)

    chat.write("20", to=question)

    assert (texts_of(chat), written(admin, item_id)) == ([GONE], [])


def test_an_entry_the_record_no_longer_takes_is_refused(chat, conn, admin, user):
    item_id = money_item(conn, user, "owe")
    question = asked_entry(chat, admin, user, item_id, "repayment")
    [first] = ledger.history(conn, user, item_id)
    ledger.reverse(conn, user, first.id, NOW, "reversed:1")

    chat.write("20", to=question)

    assert (texts_of(chat), written(admin, item_id)) == ([GONE], [])


def test_an_entry_marks_the_reminder_for_editing(chat, conn, admin, user, queue):
    item_id = money_item(conn, user, "owe")
    queue.send(queue.row(item_id))
    question = asked_entry(chat, admin, user, item_id, "repayment")

    chat.write("20", to=question)

    assert "editMessageText" in [method for method, _ in chat.fake.calls]
