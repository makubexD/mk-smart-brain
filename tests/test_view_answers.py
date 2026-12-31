"""The questions an item's view asks, and the view their answers bring (spec-telegram.md section 5)."""

from datetime import date
from decimal import Decimal

import pytest

from brain import callbacks, follow_up, items, ledger, lists, prompts, states
from test_answers import chat, prompts_of  # noqa: F401  fixture
from test_bot_updates import sender_id  # noqa: F401  fixture
from test_messages import (  # noqa: F401  `admin` and the like are fixtures
    FRIDAY,
    LATER,
    LIMA,
    NOW,
    admin,
    at,
    conn,
    create,
    no_holidays,
    queue,
    repeating,
    user,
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


def test_a_name_the_ledger_refuses_names_who_holds_and_changes_nothing(chat, conn, admin, user):
    held(conn, user, lists.add(conn, user, "person", "Ana"))
    item_id = held(conn, user, lists.add(conn, user, "person", "Beto"))

    named(chat, admin, user, item_id, "o", "Ana")

    assert texts_of(chat) == ["Ya guardas dinero de Ana en «Foco»"]
    assert counterparties(admin, item_id) == [("Beto",)]
    assert prompts_of(admin, user)[-1][1]  # asking again would only be refused again


def test_a_refused_pick_of_an_archived_person_leaves_them_archived(chat, conn, admin, user):
    ana = lists.add(conn, user, "person", "Ana")
    held(conn, user, ana)
    item_id = held(conn, user, lists.add(conn, user, "person", "Beto"))
    admin.execute("UPDATE person SET archived_at = %s WHERE id = %s", [LATER, ana])

    tap(chat, item_id, callbacks.SET_NAMED, "o", ana)

    assert "Ya guardas dinero de Ana en «Foco»" in texts_of(chat)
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

    assert texts_of(chat) == ["Ya guardas dinero de Ana en «Foco»"]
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
    assert texts_of(chat) == [prompts.hinted(f"¿Cuánto? {what} · «Foco»")]

    chat.write("20 soles", to=question)

    assert written(admin, item_id) == [(entry_type, Decimal(20))]
    [said] = texts_of(chat)
    assert said.startswith("Foco\n")


@pytest.mark.parametrize("entry_type", ["repayment", "write_off"])
def test_an_entry_that_settles_the_debt_shows_it_done_with_its_undo(chat, conn, admin, user, entry_type):
    item_id = money_item(conn, user, "owe")
    question = asked_entry(chat, admin, user, item_id, entry_type)

    chat.write("50", to=question)

    assert (state_of(admin, item_id), views(chat)) == ("done", [[[UNDO], ["Historial"], [BACK]]])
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

    assert texts_of(chat) == [prompts.hinted("No entendí. ¿Cuánto? Pagué · «Foco»")]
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


def offered(chat):
    """The one offer said: its text and `{label: callback_data}`."""
    [params] = [params for method, params in chat.fake.calls if method == "sendMessage"]
    keyboard = params.get("reply_markup", {}).get("inline_keyboard", [])
    return params["text"], {button["text"]: button["callback_data"] for row in keyboard for button in row}


def redrawn(chat):
    """The same, of the message the tap edited."""
    [params] = [params for method, params in chat.fake.calls if method == "editMessageText"]
    keyboard = params["reply_markup"]["inline_keyboard"]
    return params["text"], {button["text"]: button["callback_data"] for row in keyboard for button in row}


def toasts(chat):
    return [params.get("text") for method, params in chat.fake.calls if method == "answerCallbackQuery"]


def amounts_of(admin, item_id):
    """What was written from a chat, the raise of a debt too."""
    query = "SELECT entry_type, amount FROM ledger_entry WHERE item_id = %s AND request_key LIKE 'tg:%%' ORDER BY 1, 2"
    return admin.execute(query, [item_id]).fetchall()


def above(chat, admin, user, item_id, entry_type="repayment", amount="120"):
    chat.write(amount, to=asked_entry(chat, admin, user, item_id, entry_type))
    return offered(chat)


SKIP = "No anotar"


def rest(left):
    return f"Anotar solo {left} soles"


def raising(amount):
    return f"Subir la deuda y anotar {amount} soles"


def test_a_payment_above_a_debt_offers_the_rest_or_a_raise(chat, conn, admin, user):
    item_id = money_item(conn, user, "owe", 100)

    text, buttons = above(chat, admin, user, item_id)

    assert text == "Solo queda 100 soles. ¿Qué hago?"
    assert list(buttons) == [rest(100), raising(120), SKIP]
    assert written(admin, item_id) == []


def test_recording_only_the_rest_settles_the_debt(chat, conn, admin, user):
    item_id = money_item(conn, user, "owe", 100)
    _, buttons = above(chat, admin, user, item_id)

    chat.tap(buttons[rest(100)])

    assert (state_of(admin, item_id), amounts_of(admin, item_id)) == ("done", [("repayment", 100)])
    assert list(redrawn(chat)[1])[0] == UNDO


def test_raising_the_debt_records_the_whole_payment_and_undo_keeps_the_raise(chat, conn, admin, user):
    item_id = money_item(conn, user, "owe", 100)
    _, buttons = above(chat, admin, user, item_id)

    chat.tap(buttons[raising(120)])

    both = [("adjustment_up", 20), ("repayment", 120)]
    assert (state_of(admin, item_id), amounts_of(admin, item_id)) == ("done", both)
    chat.tap(redrawn(chat)[1][UNDO])
    query = "SELECT outstanding FROM item_balance WHERE item_id = %s"
    assert (state_of(admin, item_id), admin.execute(query, [item_id]).fetchone()[0]) == ("open", 120)


@pytest.mark.parametrize(
    "direction, entry_type",
    [("held", "repayment"), ("advance", "repayment"), ("owe", "write_off"), ("owe", "adjustment_down")],
)
def test_what_is_no_payment_of_a_debt_offers_only_the_rest(chat, conn, admin, user, direction, entry_type):
    item_id = money_item(conn, user, direction, 100)
    _, buttons = above(chat, admin, user, item_id, entry_type)

    assert list(buttons) == [rest(100), SKIP]
    chat.tap(buttons[rest(100)])

    assert amounts_of(admin, item_id) == [(entry_type, 100)]


def paid_off(conn, user_id, direction="owe"):
    """Nothing left, the item still open: the raise that a payment used is reversed."""
    item_id = money_item(conn, user_id, direction, 100)
    if direction == "owe":
        raised = ledger.record(conn, user_id, item_id, NOW, "adjustment_up", 20, "raise:1")
        ledger.record(conn, user_id, item_id, NOW, "repayment", 100, "paid:1")
        ledger.reverse(conn, user_id, raised.entry_id, NOW, "reversed:1")
    else:
        ledger.record(conn, user_id, item_id, NOW, "repayment", 100, "paid:1")
    return item_id


@pytest.mark.parametrize("direction, labels", [("owe", [raising(30), SKIP]), ("held", [SKIP])])
def test_with_nothing_left_the_rest_is_not_offered(chat, conn, admin, user, direction, labels):
    item_id = paid_off(conn, user, direction)

    _, buttons = above(chat, admin, user, item_id, amount="30")

    assert list(buttons) == labels


def test_an_amount_missing_since_the_offer_says_it_is_unknown(chat, conn, admin, user):
    item_id = money_item(conn, user, "owe", 100)
    _, buttons = above(chat, admin, user, item_id)
    [first] = ledger.history(conn, user, item_id)
    ledger.reverse(conn, user, first.id, NOW, "reversed:1")

    chat.tap(buttons[raising(120)])

    assert redrawn(chat) == ("No sé cuánto es. Anota primero el monto", {})
    assert amounts_of(admin, item_id) == []


def test_the_answer_above_the_balance_sent_twice_offers_it_twice(chat, conn, admin, user):
    item_id = money_item(conn, user, "owe", 100)
    first = above(chat, admin, user, item_id)

    chat.again()

    assert (offered(chat), written(admin, item_id)) == (first, [])


@pytest.mark.parametrize("label", [rest(100), raising(120)], ids=["rest", "raise"])
def test_a_double_tap_on_an_offer_writes_once(chat, conn, admin, user, label):
    item_id = money_item(conn, user, "owe", 100)
    _, buttons = above(chat, admin, user, item_id)
    chat.tap(buttons[label])
    once = amounts_of(admin, item_id)

    chat.tap(buttons[label])

    assert (amounts_of(admin, item_id), toasts(chat)) == (once, ["Ya estaba hecho"])


@pytest.mark.parametrize(
    "first, second",
    [(raising(120), rest(100)), (rest(100), raising(120))],
    ids=["rest after raise", "raise after rest"],
)
def test_the_other_button_after_one_says_the_balance_changed(chat, conn, admin, user, first, second):
    item_id = money_item(conn, user, "owe", 100)
    _, buttons = above(chat, admin, user, item_id)
    chat.tap(buttons[first])
    once = amounts_of(admin, item_id)

    chat.tap(buttons[second])

    assert (amounts_of(admin, item_id), toasts(chat)) == (once, ["El saldo cambió"])


def test_another_offer_at_the_same_balance_says_it_changed(chat, conn, admin, user):
    item_id = money_item(conn, user, "owe", 100)
    _, first = above(chat, admin, user, item_id, amount="120")
    _, second = above(chat, admin, user, item_id, amount="150")
    chat.tap(first[raising(120)])
    once = amounts_of(admin, item_id)

    chat.tap(second[raising(150)])

    assert (amounts_of(admin, item_id), toasts(chat)) == (once, ["El saldo cambió"])


def test_a_stale_offer_is_made_again_with_what_is_left(chat, conn, admin, user):
    item_id = money_item(conn, user, "owe", 100)
    _, buttons = above(chat, admin, user, item_id)
    ledger.record(conn, user, item_id, NOW, "repayment", 30, "paid:1")

    chat.tap(buttons[rest(100)])

    text, again = redrawn(chat)
    assert (text, list(again)) == ("Solo queda 70 soles. ¿Qué hago?", [rest(70), raising(120), SKIP])
    assert (toasts(chat), amounts_of(admin, item_id)) == (["El saldo cambió"], [])


def test_a_stale_offer_that_now_fits_asks_the_amount_again(chat, conn, admin, user):
    item_id = money_item(conn, user, "owe", 100)
    _, buttons = above(chat, admin, user, item_id)
    ledger.record(conn, user, item_id, NOW, "adjustment_up", 50, "raise:1")

    chat.tap(buttons[raising(120)])

    assert (toasts(chat), texts_of(chat)) == (["El saldo cambió"], [prompts.hinted("¿Cuánto? Pagué · «Foco»")])
    assert amounts_of(admin, item_id) == []


def test_an_offer_on_an_item_dropped_since_is_gone(chat, conn, admin, user):
    item_id = money_item(conn, user, "held", 100)
    _, buttons = above(chat, admin, user, item_id)
    ledger.drop(conn, user, item_id, "drop:1", NOW, balance="keep")

    chat.tap(buttons[rest(100)])

    assert (toasts(chat), amounts_of(admin, item_id)) == ([GONE], [])


def test_more_above_the_balance_in_another_currency_is_asked_again(chat, conn, admin, user):
    item_id = money_item(conn, user, "owe", 100)

    chat.write("200 dólares", to=asked_entry(chat, admin, user, item_id, "repayment"))

    assert texts_of(chat) == [prompts.hinted("No entendí. ¿Cuánto? Pagué · «Foco»")]


@pytest.mark.parametrize("cents, action", [("5000", callbacks.PAY_REST), ("9999999999999999999", callbacks.PAY_RAISE)])
def test_an_invented_amount_that_does_not_fit_writes_nothing(chat, conn, admin, user, cents, action):
    item_id = money_item(conn, user, "owe", 100)

    tap(chat, item_id, action, "r", cents, 1)

    assert (toasts(chat), amounts_of(admin, item_id)) == ([GONE], [])


TOTAL, USUAL = callbacks.FIELDS
ASKED_AS = {TOTAL: "Total acordado", USUAL: "Monto habitual"}


def field_item(conn, user_id, field):
    item_id = money_item(conn, user_id, "advance" if field == TOTAL else "owe", 0)
    if field == USUAL:
        follow_up.set_repeat(conn, user_id, item_id, NOW, 1, "month")
    return item_id


def field_of(admin, item_id, field):
    column = {TOTAL: "agreed_total", USUAL: "usual_amount"}[field]
    return admin.execute(f"SELECT {column} FROM money WHERE item_id = %s", [item_id]).fetchone()[0]


def asked_field(chat, admin, user, item_id, field):
    tap(chat, item_id, callbacks.ASK_FIELD, field)
    return prompts_of(admin, user)[-1][0]


@pytest.mark.parametrize("field", [TOTAL, USUAL])
def test_a_field_is_set_and_changed_by_its_answer(chat, conn, admin, user, field):
    item_id = field_item(conn, user, field)
    for value in (900, 800):
        question = asked_field(chat, admin, user, item_id, field)
        assert texts_of(chat) == [prompts.hinted(f"¿Cuánto? {ASKED_AS[field]} · «Foco»")]

        chat.write(f"{value} soles", to=question)

        assert field_of(admin, item_id, field) == value
        [said] = texts_of(chat)
        assert said.startswith("Foco\n")
    chat.again()
    assert field_of(admin, item_id, field) == 800


@pytest.mark.parametrize("field", [TOTAL, USUAL])
@pytest.mark.parametrize("answer", ["20 dólares", "mucho", "0"], ids=["other currency", "no number", "zero"])
def test_an_answer_that_is_no_amount_for_a_field_is_asked_again(chat, conn, admin, user, field, answer):
    item_id = field_item(conn, user, field)
    question = asked_field(chat, admin, user, item_id, field)

    chat.write(answer, to=question)

    assert texts_of(chat) == [prompts.hinted(f"No entendí. ¿Cuánto? {ASKED_AS[field]} · «Foco»")]
    assert field_of(admin, item_id, field) is None


@pytest.mark.parametrize("field", [TOTAL, USUAL])
@pytest.mark.parametrize("change", ["no longer takes it", "no record"])
def test_a_field_the_item_lost_since_the_question_is_gone(chat, conn, admin, user, field, change):
    item_id = field_item(conn, user, field)
    question = asked_field(chat, admin, user, item_id, field)
    if change == "no record":
        ledger.remove_money(conn, user, item_id, NOW)
    elif field == TOTAL:
        ledger.set_money(conn, user, item_id, NOW, "owed")
    else:
        follow_up.set_repeat(conn, user, item_id, NOW, None, None)

    chat.write("20", to=question)

    assert texts_of(chat) == [GONE]


HELD_QUESTION = prompts.hinted("¿De quién es el dinero?")


def held_name_asked(chat, admin, user):
    chat.tap(callbacks.pack(callbacks.NEW_HELD))
    assert texts_of(chat) == [HELD_QUESTION]
    return prompts_of(admin, user)[-1][0]


def held_of(admin, user):
    """The title, person and currency of each held item."""
    query = (
        "SELECT i.title, ip.person_id, m.currency FROM money AS m JOIN item AS i ON i.id = m.item_id"
        " JOIN item_person AS ip ON ip.item_id = m.item_id AND ip.role = 'counterparty'"
        " WHERE m.user_id = %s AND m.direction = 'held' ORDER BY i.created_at, i.title"
    )
    return admin.execute(query, [user]).fetchall()


def keyboards(chat):
    sent = [params for method, params in chat.fake.calls if method == "sendMessage"]
    return [params["reply_markup"]["inline_keyboard"] for params in sent]


@pytest.mark.parametrize("known", [False, True], ids=["a new name", "a known name"])
def test_a_name_opens_the_money_kept_for_them_and_a_repeat_makes_one_item(chat, conn, admin, user, known):
    person_id = lists.add(conn, user, "person", "Ana") if known else None
    question = held_name_asked(chat, admin, user)

    chat.write("Ana", to=question)

    [(title, given, currency)] = held_of(admin, user)
    assert (title, currency) == ("Dinero de Ana", "PEN")
    assert person_id in (None, given)
    [said] = texts_of(chat)
    assert said.startswith("Dinero de Ana")
    [keyboard] = keyboards(chat)
    assert keyboard[-1][0]["callback_data"] == callbacks.pack(callbacks.LIST, callbacks.HELD_LIST, "", "", "1")

    chat.again()

    assert texts_of(chat) == [said]
    assert len(held_of(admin, user)) == 1


def held_for(conn, user_id, person_id, title, currency="PEN"):
    item_id = items.create(conn, user_id, NOW, title, people=[(person_id, "counterparty")]).item_id
    ledger.set_money(conn, user_id, item_id, NOW, "held", currency)
    return item_id


def test_the_item_that_keeps_their_money_is_opened(chat, conn, admin, user):
    person_id = lists.add(conn, user, "person", "Ana")
    held_for(conn, user, person_id, "Junta")

    chat.write("Ana", to=held_name_asked(chat, admin, user))

    [said] = texts_of(chat)
    assert said.startswith("Junta\n")
    assert held_of(admin, user) == [("Junta", person_id, "PEN")]
    assert admin.execute("SELECT count(*) FROM item WHERE user_id = %s", [user]).fetchone() == (1,)


def test_money_kept_in_another_currency_gets_an_item_in_the_default(chat, conn, admin, user):
    person_id = lists.add(conn, user, "person", "Ana")
    held_for(conn, user, person_id, "Junta", "USD")

    chat.write("Ana", to=held_name_asked(chat, admin, user))

    assert sorted(held_of(admin, user)) == [("Dinero de Ana", person_id, "PEN"), ("Junta", person_id, "USD")]


def two_anas(conn, admin, user):
    first, second = lists.add(conn, user, "person", "Ana"), lists.add(conn, user, "person", "Otra")
    admin.execute("UPDATE person SET name = 'Ana' WHERE id = %s", [second])
    return first, second


def test_a_name_of_two_people_is_picked_once(chat, conn, admin, user):
    _, second = two_anas(conn, admin, user)
    question = held_name_asked(chat, admin, user)

    chat.write("Ana", to=question)

    assert texts_of(chat) == ["¿Para cuál?"]
    [keyboard] = keyboards(chat)
    assert [button["text"] for row in keyboard for button in row] == ["Ana", "Ana"]
    assert held_of(admin, user) == []
    chat.again()
    assert texts_of(chat) == ["¿Para cuál?"]
    datas = [row[0]["callback_data"] for row in keyboard]
    picks = {callbacks.to_id(callbacks.unpack(data)[1][1]): data for data in datas}

    for _ in range(2):
        chat.tap(picks[second])

        [said] = texts_of(chat)
        assert said.startswith("Dinero de Ana")
        assert held_of(admin, user) == [("Dinero de Ana", second, "PEN")]


@pytest.mark.parametrize("parts", [("x", "y"), (), ("unknown person",)], ids=["no ids", "no parts", "unknown person"])
def test_an_invented_pick_writes_nothing(chat, conn, admin, user, parts):
    two_anas(conn, admin, user)
    chat.write("Ana", to=held_name_asked(chat, admin, user))
    if parts == ("unknown person",):
        [keyboard] = keyboards(chat)
        prompt_id = callbacks.to_id(callbacks.unpack(keyboard[0][0]["callback_data"])[1][0])
        parts = (prompt_id, user)

    chat.tap(callbacks.pack(callbacks.PICK_HELD, *parts))

    assert (texts_of(chat), held_of(admin, user)) == ([], [])


@pytest.mark.parametrize("name", ["   ", "a" * 201], ids=["blank", "too long"])
def test_a_held_name_that_cannot_be_kept_is_asked_again(chat, conn, admin, user, name):
    chat.write(name, to=held_name_asked(chat, admin, user))

    assert texts_of(chat) == [f"No entendí. {HELD_QUESTION}"]
    assert admin.execute("SELECT count(*) FROM person WHERE user_id = %s", [user]).fetchone() == (0,)


def picks_of(chat):
    """The data of each person's button, by person."""
    [keyboard] = keyboards(chat)
    datas = [row[0]["callback_data"] for row in keyboard]
    return {callbacks.to_id(callbacks.unpack(data)[1][1]): data for data in datas}


def test_picking_the_other_person_of_the_name_opens_their_money(chat, conn, admin, user):
    first, second = two_anas(conn, admin, user)
    chat.write("Ana", to=held_name_asked(chat, admin, user))
    picks = picks_of(chat)

    chat.tap(picks[first])
    chat.tap(picks[second])

    # Saved at the same instant under one title, so their order is not fixed.
    assert sorted(given for _, given, _ in held_of(admin, user)) == sorted([first, second])


def test_an_old_pick_does_not_show_money_closed_since(chat, conn, admin, user):
    _, second = two_anas(conn, admin, user)
    chat.write("Ana", to=held_name_asked(chat, admin, user))
    pick = picks_of(chat)[second]
    chat.tap(pick)
    [(item_id,)] = admin.execute("SELECT id FROM item WHERE user_id = %s", [user]).fetchall()
    ledger.done(conn, user, item_id, "done:1", LATER)
    admin.execute("UPDATE person SET archived_at = %s WHERE id = %s", [LATER, second])

    chat.tap(pick)

    assert chat.fake.calls[-1][1]["text"] == GONE
    assert len(held_of(admin, user)) == 1
    assert admin.execute("SELECT archived_at IS NULL FROM person WHERE id = %s", [second]).fetchone() == (False,)


@pytest.mark.parametrize("change", [("owed", "PEN"), ("owe", "USD")], ids=["direction", "currency"])
def test_an_answer_to_a_question_of_the_record_as_it_was_is_gone(chat, conn, admin, user, change):
    item_id = money_item(conn, user, "owe", 0)
    question = asked_entry(chat, admin, user, item_id, "principal")
    ledger.set_money(conn, user, item_id, LATER, *change)

    chat.write("20", to=question)

    assert texts_of(chat) == [GONE]
    assert admin.execute("SELECT count(*) FROM ledger_entry WHERE item_id = %s", [item_id]).fetchone() == (0,)


@pytest.mark.parametrize("archived", [False, True], ids=["active", "archived"])
def test_a_repeat_of_a_refused_name_says_who_holds_again(chat, conn, admin, user, archived):
    ana = lists.add(conn, user, "person", "Ana")
    held(conn, user, ana)
    if archived:
        admin.execute("UPDATE person SET archived_at = %s WHERE id = %s", [LATER, ana])
    item_id = held(conn, user, lists.add(conn, user, "person", "Beto"))
    named(chat, admin, user, item_id, "o", "Ana")

    chat.again()

    assert texts_of(chat) == ["Ya guardas dinero de Ana en «Foco»"]
    assert counterparties(admin, item_id) == [("Beto",)]
