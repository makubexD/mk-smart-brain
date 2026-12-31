"""What a reply to one of the bot's questions does. It calls an operation of its module and holds no rule of its own.

An answer and whether it was used are one transaction, so a question is answered once. The one exception is the date
for «Posponer todo», whose lines each have their own, as `item_taps` snoozes them.
"""

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import partial

import psycopg

from brain import (
    actions,
    callbacks,
    capture,
    capture_store,
    follow_up,
    follow_up_store,
    item_taps,
    items,
    layout,
    ledger,
    line_facts,
    lists,
    messages,
    money_actions,
    occurrences,
    outbox_store,
    pacing,
    prompts,
    read_answers,
    replies,
    screens,
    settings_taps,
    settings_text,
    states,
    trip_taps,
    view_edit_text,
    view_money,
    view_money_text,
    week_taps,
    week_text,
)  # fmt: skip
from brain.calendar_store import zone_of
from brain.channel import Line
from brain.db.session import as_user
from brain.errors import AboveBalance, HeldOpen, NotFound, SeveralPeople
from brain.outgoing import Outgoing, say


@dataclass(frozen=True)
class _Answer:
    """A reply and the question it replies to."""

    conn: psycopg.Connection
    user_id: uuid.UUID
    at: datetime
    chat_id: int
    message_id: str
    text: str = field(repr=False)
    said_at: datetime  # its days are read from here
    prompt: prompts.Prompt


def reply(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, message: dict) -> Outgoing | None:
    """None when the message it replies to is no question."""
    with as_user(conn, user_id):
        question_id = str(message["reply_to_message"]["message_id"])
        if prompts.kind_in(conn, user_id, question_id) == "trip_days":
            # Before the row is locked: removing a trip takes the schedule, then the trip's questions.
            follow_up_store.schedule_lock(conn, user_id)
        prompt = prompts.find_in(conn, user_id, question_id)
        if prompt is None or prompt.kind not in _KINDS:
            return None
        answer = _Answer(
            conn,
            user_id,
            at,
            message["chat"]["id"],
            str(message["message_id"]),
            message["text"],
            datetime.fromtimestamp(message["date"], UTC),
            prompt,
        )
        if prompts.is_cancel(answer.text):
            return _cancel(answer)
        every_line = prompt.kind == "snooze" and prompt.item_id is None
        apply, rebuild = (_snooze_all_apply, _snooze_all_said) if every_line else _KINDS[prompt.kind]
        if prompt.used_at:
            # The same message again: the send failed after the commit, so it is said again.
            if prompt.answer_message_id == answer.message_id:
                return rebuild(answer)
            return _said(answer, prompts.say("answer.answered"))
        if not every_line:
            return _once(answer, apply)
    # It opens a transaction for each line.
    return apply(answer)


def _cancel(answer: _Answer) -> Outgoing:
    """Closes the question and writes nothing else.

    Asking «Otra fecha» removed the buttons of its message: a reminder is drawn again, keep or drop is asked again.
    """
    prompt = answer.prompt
    if not prompt.used_at:
        _use(answer)
    elif prompt.answer_message_id != answer.message_id:
        return _said(answer, prompts.say("answer.answered"))
    said = _said(answer, prompts.say("answer.cancelled"))
    if prompt.kind != "reschedule" or prompt.subject == prompts.VIEW_SUBJECT:
        return said
    if prompt.subject == prompts.KEEP_OR_DROP_SUBJECT:
        return _asked_again(answer, said)
    outbox_store.mark_stale(answer.conn, answer.user_id, [prompt.item_id], answer.at)
    return replace(said, redraw=True)


def _asked_again(answer: _Answer, said: Outgoing) -> Outgoing:
    """`said` and keep or drop, if it is still about the same occurrence and snooze: else its date would move a
    later one.
    """
    conn, user_id, item_id = answer.conn, answer.user_id, answer.prompt.item_id
    states.lock_item(conn, user_id, item_id)
    # None once the item is closed, or kept or moved since.
    standing = follow_up.standing_snooze_in(conn, user_id, item_id, answer.at)
    if not standing or not standing.ask or standing.revision != answer.prompt.seen or _outdated(answer):
        return said
    question = say(answer.chat_id, *item_taps.keep_or_drop(conn, user_id, item_id, answer.prompt.seen))
    return replace(said, calls=(*said.calls, question))


def ask_held() -> Outgoing:
    """«Nuevo…» of the held money: whose it is."""
    question = prompts.Question("new_name", prompts.say("ask.held_name"), subject=_HELD)
    return Outgoing(asks=(question,))


def pick_held(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, message: dict, parts: Sequence[str]
) -> Outgoing:
    """The person picked among those of the typed name, and the view of the money kept for them."""
    gone = Outgoing(toast=layout.say("gone"))
    try:
        prompt_id, person_id = map(callbacks.to_id, parts)
    except ValueError:
        return gone
    with as_user(conn, user_id):
        # The prompt row first, as `reply` takes them; both before the item lock, as `take_in` asks.
        prompt = prompts.get_in(conn, user_id, prompt_id)
        lists.take_turns_adding(conn, user_id)
        people = lists.entries_in(conn, user_id, "person", archived=True)
        asked = prompt is not None and (prompt.kind, prompt.subject) == ("new_name", _HELD)
        if not asked or person_id not in {entry.id for entry in people}:
            return gone

        def restored() -> uuid.UUID:
            lists.restore_in(conn, user_id, "person", person_id)
            return person_id

        view = _held_view(conn, user_id, at, prompt_id, restored)
        if view is None:
            return gone
    return Outgoing((say(message["chat"]["id"], *view),))


def _held_view(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    prompt_id: uuid.UUID,
    take_person: Callable[[], uuid.UUID],
) -> tuple[str, layout.Keyboard] | None:
    """The view of the money kept for the person `take_person` gives, which goes back to `/guardado`. None when
    `held_item_in` is, and then what `take_person` wrote is undone: an archived person stays archived.
    """
    view = None
    with conn.transaction():
        person_id = take_person()
        title = money_actions.held_title_in(conn, user_id, person_id)
        item_id = money_actions.held_item_in(conn, user_id, at, person_id, f"tg:held:{prompt_id}:{person_id}", title)
        if item_id is None:
            raise psycopg.Rollback
        view = screens.item_view_in(conn, user_id, at, item_id, [callbacks.HELD_LIST, "", "", "1"])
    return view


def _held_apply(answer: _Answer) -> Outgoing:
    """A typed name for money to keep. A repeat finds the same person and item, so it also says it again."""
    conn, user_id = answer.conn, answer.user_id
    take_person = partial(lists.take_in, conn, user_id, "person", answer.text)
    try:
        view = _held_view(conn, user_id, answer.at, answer.prompt.id, take_person)
    except SeveralPeople as several:
        entries = lists.entries_in(conn, user_id, "person", archived=True)
        offered = [(entry.id, entry.name) for entry in entries if entry.id in several.people]
        keyboard = view_money_text.held_people(answer.prompt.id, offered)
        return Outgoing((say(answer.chat_id, prompts.say("answer.which"), keyboard),))
    if view is None:
        return _said(answer, layout.say("gone"))
    return Outgoing((say(answer.chat_id, *view),))


def ask_part(conn: psycopg.Connection, user_id: uuid.UUID, parts: Sequence[str]) -> Outgoing:
    """The question of a part that only words can confirm."""
    gone = Outgoing(toast=layout.say("gone"))
    try:
        (packed,) = parts
        with as_user(conn, user_id):
            part = capture_store.part_in(conn, user_id, callbacks.to_id(packed))
    except ValueError, NotFound:
        return gone
    if part.status != capture.OFFERED or part.kind not in _PART_KINDS:
        return gone
    kind = _PART_KINDS[part.kind]
    question = prompts.Question(kind, prompts.say(_PLAIN_QUESTIONS[kind]), part_id=part.id)
    return Outgoing(asks=(question,))


def _once(answer: _Answer, apply: Callable[[_Answer], Outgoing | str]) -> Outgoing:
    """The operation and the use of the question, in the open transaction."""
    try:
        # A savepoint: an operation that refuses expects its caller to roll back.
        with answer.conn.transaction():
            done = apply(answer)
    except ValueError:
        return _again(answer)
    except NotFound:
        done = "gone"
    # What wrote nothing is named by its text, and leaves the question to be answered.
    if isinstance(done, str):
        return _said(answer, layout.say(done))
    _use(answer)
    return done


def _use(answer: _Answer) -> None:
    prompts.use_in(answer.conn, answer.user_id, answer.prompt.id, answer.at, answer.message_id)


def _said(answer: _Answer, text: str) -> Outgoing:
    return Outgoing((say(answer.chat_id, text),))


def _again(answer: _Answer) -> Outgoing:
    """The same question, which stays open."""
    prompt = answer.prompt
    # The question for a new name is about an item, but its text does not name it.
    if prompt.subject == _HELD:
        question = prompts.say("ask.held_name")
    elif prompt.kind == "setting":
        question = settings_text.question(prompt.subject)
    elif prompt.kind == "days":
        question = week_text.say(f"ask_{prompt.subject}")
    elif prompt.item_id is None or prompt.kind == "new_name":
        question = prompts.say(_PLAIN_QUESTIONS[prompt.kind])
    elif prompt.kind == "money":
        question = view_money.question_in(answer.conn, answer.user_id, prompt.item_id, prompt.subject)
    else:
        title = item_taps.item_title(answer.conn, answer.user_id, prompt.item_id)
        question = prompts.say(_QUESTIONS[prompt.kind], title=title)
    asked = prompts.Question(
        prompt.kind,
        prompts.say("ask.again", question=question),
        item_id=prompt.item_id,
        part_id=prompt.part_id,
        sent_message_id=prompt.sent_message_id,
        outbox_id=prompt.outbox_id,
        seen=prompt.seen,
        subject=prompt.subject,
        trip_id=prompt.trip_id,
    )
    return Outgoing(asks=(asked,))


def _title_apply(answer: _Answer) -> Outgoing | str:
    conn, user_id, item_id = answer.conn, answer.user_id, answer.prompt.item_id
    states.lock_item(conn, user_id, item_id)
    if states.state_of(conn, user_id, item_id) != "open":
        return "gone"
    items.edit_in(conn, user_id, item_id, answer.at, title=answer.text)
    # Last, as `outbox` rows are locked last.
    outbox_store.mark_stale(conn, user_id, [item_id], answer.at)
    return _title_said(answer)


def _title_said(answer: _Answer) -> Outgoing:
    if answer.prompt.subject == prompts.VIEW_SUBJECT:
        return _view(answer)
    title = item_taps.item_title(answer.conn, answer.user_id, answer.prompt.item_id)
    return Outgoing((say(answer.chat_id, prompts.say("answer.title", title=title)),), redraw=True)


def _note_apply(answer: _Answer) -> Outgoing | str:
    conn, user_id, item_id = answer.conn, answer.user_id, answer.prompt.item_id
    states.lock_item(conn, user_id, item_id)
    if states.state_of(conn, user_id, item_id) != "open":
        return "gone"
    # A blank one would empty the note, which «Quitar» does.
    if not answer.text.strip():
        raise ValueError("a blank note")
    items.edit_in(conn, user_id, item_id, answer.at, note=answer.text)
    # Last, as `outbox` rows are locked last.
    outbox_store.mark_stale(conn, user_id, [item_id], answer.at)
    return _view(answer)


def _name_apply(answer: _Answer) -> Outgoing | str:
    """A typed name for the item's category, project or person, added if it is new."""
    if answer.prompt.subject == _HELD:
        return _held_apply(answer)
    conn, user_id, item_id, field = answer.conn, answer.user_id, answer.prompt.item_id, answer.prompt.subject
    # Before the item lock, as `take_in` asks.
    lists.take_turns_adding(conn, user_id)
    states.lock_item(conn, user_id, item_id)
    if states.state_of(conn, user_id, item_id) != "open":
        return "gone"
    kind = actions.kind_of(field)
    try:
        # Together, so that a refused name is neither added nor restored.
        with conn.transaction():
            entry_id = lists.take_in(conn, user_id, kind, answer.text)
            actions.give_in(conn, user_id, item_id, answer.at, field, entry_id)
    except SeveralPeople as several:
        return _which(answer, several.people)
    except HeldOpen as held:
        # The name was read: asking it again would only be refused again, so the question is used.
        return _held_open_said(answer, held.item_id)
    # Last, as `outbox` rows are locked last.
    outbox_store.mark_stale(conn, user_id, [item_id], answer.at)
    return _view(answer)


def _held_open_said(answer: _Answer, holder_id: uuid.UUID) -> Outgoing:
    said, keyboard = item_taps.held_open_in(answer.conn, answer.user_id, holder_id, screens.place_in([]))
    return Outgoing((say(answer.chat_id, said, keyboard),))


def _refused_holder(answer: _Answer, person_id: uuid.UUID) -> uuid.UUID | None:
    """The item that still holds the money the named person would get here. Writes nothing."""
    conn, user_id, item_id, field = answer.conn, answer.user_id, answer.prompt.item_id, answer.prompt.subject
    states.lock_item(conn, user_id, item_id)
    try:
        with conn.transaction():
            # As `take_in` did the first time: an archived person cannot be given.
            lists.restore_in(conn, user_id, "person", person_id)
            actions.give_in(conn, user_id, item_id, answer.at, field, person_id)
            raise psycopg.Rollback
    except HeldOpen as held:
        return held.item_id
    return None


def _which(answer: _Answer, people: Sequence[uuid.UUID]) -> Outgoing:
    """The name is several people's: the tap picks one, so the item is unchanged yet."""
    entries = lists.entries_in(answer.conn, answer.user_id, "person", archived=True)
    offered = [entry for entry in entries if entry.id in people]
    place = screens.place_in([])
    keyboard = view_edit_text.which_menu(answer.prompt.item_id, answer.prompt.subject, offered, place)
    return Outgoing((say(answer.chat_id, prompts.say("answer.which"), keyboard),))


def _name_said(answer: _Answer) -> Outgoing:
    if answer.prompt.subject == _HELD:
        return _held_apply(answer)
    conn, user_id = answer.conn, answer.user_id
    if answer.prompt.subject.startswith("person_"):
        people = lists.named_in(conn, user_id, "person", answer.text)
        if len(people) > 1:
            return _which(answer, people)
        if people and (holder_id := _refused_holder(answer, people[0])):
            return _held_open_said(answer, holder_id)
    return _view(answer)


def _setting_apply(answer: _Answer) -> Outgoing:
    settings_taps.answer_in(answer.conn, answer.user_id, answer.at, answer.prompt.subject, answer.text)
    return _setting_said(answer)


def _setting_said(answer: _Answer) -> Outgoing:
    screen = settings_taps.screen_in(answer.conn, answer.user_id, answer.prompt.subject)
    return Outgoing((say(answer.chat_id, *screen),))


def _zone_apply(answer: _Answer) -> Outgoing:
    settings_taps.zone_answer_in(answer.conn, answer.user_id, answer.at, answer.text)
    return _zone_said(answer)


def _zone_said(answer: _Answer) -> Outgoing:
    screen = settings_taps.zone_screen_in(answer.conn, answer.user_id)
    return Outgoing((say(answer.chat_id, *screen),))


def _hours_said(answer: _Answer) -> Outgoing:
    """The typed hours with «Guardar»: the answer itself writes nothing."""
    screen = week_taps.hours_answer(answer.prompt.subject, answer.prompt.seen, answer.text)
    return Outgoing((say(answer.chat_id, *screen),))


def _days_apply(answer: _Answer) -> Outgoing:
    week_taps.days_answer_in(answer.conn, answer.user_id, answer.at, answer.prompt.subject, answer.text, answer.said_at)
    return _days_said(answer)


def _days_said(answer: _Answer) -> Outgoing:
    screen = week_taps.days_off_in(answer.conn, answer.user_id, answer.at)
    return Outgoing((say(answer.chat_id, *screen),))


def _trip_days_apply(answer: _Answer) -> Outgoing:
    trip_taps.answer_in(answer.conn, answer.user_id, answer.at, answer.prompt.trip_id, answer.text, answer.said_at)
    return _trip_days_said(answer)


def _trip_days_said(answer: _Answer) -> Outgoing:
    screen = trip_taps.answered_screen_in(
        answer.conn, answer.user_id, answer.at, answer.prompt.trip_id, answer.text, answer.said_at
    )
    if screen is None:
        return _said(answer, layout.say("gone"))
    return Outgoing((say(answer.chat_id, *screen),))


def _day(answer: _Answer) -> tuple[date | None, date]:
    """The day the answer names, and today."""
    return read_day(answer.conn, answer.user_id, answer.at, answer.text, answer.said_at)


def read_day(
    conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, text: str, said_at: datetime
) -> tuple[date | None, date]:
    """The day `text` names as said at `said_at`, and the user's today."""
    calendar = follow_up_store.calendar_in(conn, user_id, at)
    day = read_answers.day(text, said_at, calendar.zone, calendar.is_asleep)
    return day, at.astimezone(calendar.zone).date()


def _outdated(answer: _Answer) -> str | None:
    """The text that refuses a date question the item has left behind."""
    conn, user_id, item_id, since = answer.conn, answer.user_id, answer.prompt.item_id, answer.prompt.created_at
    if refused := item_taps.closed_since(conn, user_id, item_id, since):
        return refused
    return "gone" if item_taps.moved_on_since(conn, user_id, item_id, since) else None


def _snooze_apply(answer: _Answer) -> Outgoing | str:
    conn, user_id, item_id = answer.conn, answer.user_id, answer.prompt.item_id
    states.lock_item(conn, user_id, item_id)
    # Before the text is read: asked again, the question would be newer than what was closed.
    if refused := _outdated(answer):
        return refused
    day, _ = _day(answer)
    if day is None:
        raise ValueError("no day in the answer")
    if not follow_up.snooze_in(conn, user_id, item_id, answer.at, "date", answer.prompt.seen, day):
        return "gone"
    outbox_store.mark_stale(conn, user_id, [item_id], answer.at)
    return _snooze_said(answer)


def _snoozed_text(day: date, today: date) -> str:
    return prompts.say("answer.snoozed", day=layout.day_text(day, today.year))


def snoozed_lines(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    item_id: uuid.UUID,
    revision: int,
    day: date,
    today: date,
) -> list[tuple[str, layout.Keyboard]]:
    """What is said of a snooze to a day, with its undo, and keep or drop if due. `revision` is the one it made."""
    data = callbacks.pack(callbacks.UNDO_SNOOZE, item_id, revision)
    lines = [(_snoozed_text(day, today), [[{"text": layout.say("undo"), "callback_data": data}]])]
    standing = follow_up.standing_snooze_in(conn, user_id, item_id, at)
    if standing and standing.ask and standing.revision == revision:
        lines.append(item_taps.keep_or_drop(conn, user_id, item_id, revision))
    return lines


def _snooze_said(answer: _Answer) -> Outgoing:
    conn, user_id, item_id = answer.conn, answer.user_id, answer.prompt.item_id
    # The revision this answer's snooze made.
    revision = answer.prompt.seen + 1
    if answer.prompt.subject == prompts.VIEW_SUBJECT:
        view = screens.snoozed_view_in(conn, user_id, answer.at, item_id, screens.place_in([]), revision)
        return _shown(answer, view)
    lines = snoozed_lines(conn, user_id, answer.at, item_id, revision, *_day(answer))
    return Outgoing(tuple(say(answer.chat_id, *each) for each in lines), redraw=True)


def _shown(answer: _Answer, view: tuple[str, layout.Keyboard]) -> Outgoing:
    """An item's view as a new message, which goes back to the first page of «Pendientes»."""
    return Outgoing((say(answer.chat_id, *view),), redraw=True)


def _view(answer: _Answer) -> Outgoing:
    conn, user_id, item_id = answer.conn, answer.user_id, answer.prompt.item_id
    return _shown(answer, screens.item_view_in(conn, user_id, answer.at, item_id, screens.place_in([])))


def _date_refused(answer: _Answer) -> str | None:
    """The text that refuses a new date, checked before the text is read, as for a snooze."""
    conn, user_id, item_id = answer.conn, answer.user_id, answer.prompt.item_id
    # A move checks no state and no revision, so both are compared here.
    query = (
        "SELECT i.state, f.snooze_revision FROM follow_up AS f"
        " JOIN item AS i ON i.user_id = f.user_id AND i.id = f.item_id WHERE f.user_id = %s AND f.item_id = %s"
    )
    if conn.execute(query, [user_id, item_id]).fetchone() != ("open", answer.prompt.seen):
        return "gone"
    return _outdated(answer)


def _date_apply(answer: _Answer) -> Outgoing | str:
    """The day of one of the item's roles, from its view."""
    conn, user_id, item_id = answer.conn, answer.user_id, answer.prompt.item_id
    states.lock_item(conn, user_id, item_id)
    if refused := _date_refused(answer):
        return refused
    # A repeat set since the question can rule the role out: asked again, it would be refused for ever.
    if answer.prompt.subject not in actions.offered_roles(conn, user_id, item_id):
        return "gone"
    day, _ = _day(answer)
    if day is None:
        raise ValueError("no day in the answer")
    actions.set_day_in(conn, user_id, item_id, answer.at, answer.prompt.subject, day)
    # Last, as `outbox` rows are locked last.
    outbox_store.mark_stale(conn, user_id, [item_id], answer.at)
    return _view(answer)


def _reschedule_apply(answer: _Answer) -> Outgoing | str:
    conn, user_id, item_id = answer.conn, answer.user_id, answer.prompt.item_id
    states.lock_item(conn, user_id, item_id)
    if refused := _date_refused(answer):
        return refused
    day, today = _day(answer)
    if day is None:
        raise ValueError("no day in the answer")
    old = follow_up.reschedule_in(conn, user_id, item_id, answer.at, day)
    if answer.prompt.subject == prompts.VIEW_SUBJECT:
        # Last, as `outbox` rows are locked last.
        outbox_store.mark_stale(conn, user_id, [item_id], answer.at)
        return _view(answer)
    said = layout.day_text(day, today.year)
    if old is None:
        return _said(answer, prompts.say("answer.moved_new", day=said))
    return _said(answer, prompts.say("answer.moved", day=said, old=layout.day_text(old, today.year)))


def _moved_said(answer: _Answer) -> Outgoing:
    """With the date the item has: the one before is not kept."""
    if answer.prompt.subject == prompts.VIEW_SUBJECT:
        return _view(answer)
    conn, user_id, item_id = answer.conn, answer.user_id, answer.prompt.item_id
    zone = zone_of(conn, user_id)
    if occurrence := occurrences.occurrence_of(conn, user_id, item_id):
        day = occurrence.day
    else:
        dates = occurrences.dates_of(conn, user_id, item_id)
        day = next((pacing.day_of(dates[role], zone) for role in occurrences.ROLES if role in dates), None)
    if day is None:
        return _said(answer, layout.say("gone"))
    year = answer.at.astimezone(zone).year
    return _said(answer, prompts.say("answer.moved_new", day=layout.day_text(day, year)))


def _trip_apply(answer: _Answer) -> Outgoing | str:
    day, _ = _day(answer)
    if day is None:
        raise ValueError("no day in the answer")
    return _confirm_part(answer, day, _trip_said)


def _pay_day_apply(answer: _Answer) -> Outgoing | str:
    number = read_answers.day_of_month(answer.text)
    if number is None:
        raise ValueError("no day of the month in the answer")
    return _confirm_part(answer, number)


def _confirm_part(
    answer: _Answer, choice: date | int, said: Callable[[_Answer], Outgoing] | None = None
) -> Outgoing | str:
    conn, user_id, part_id = answer.conn, answer.user_id, answer.prompt.part_id
    if capture_store.part_in(conn, user_id, part_id).status != capture.OFFERED:
        return "gone"
    capture.confirm_part_in(conn, user_id, part_id, answer.at, choice)
    return (said or _part_said)(answer)


def _part_said(answer: _Answer) -> Outgoing:
    """The reply of the part's message as it stands now, as a new message."""
    part = capture_store.part_in(answer.conn, answer.user_id, answer.prompt.part_id)
    text, keyboard = replies.of_source(answer.conn, answer.user_id, part.source_key)
    return Outgoing((say(answer.chat_id, text, keyboard),), redraw=True)


def _trip_said(answer: _Answer) -> Outgoing:
    """The message's reply, then the review of the trip from the part's day to the answered one, while it is coming."""
    said = _part_said(answer)
    part = capture_store.part_in(answer.conn, answer.user_id, answer.prompt.part_id)
    first_day = date.fromisoformat(part.value["day"])
    last_day, _ = _day(answer)
    review = trip_taps.review_of_days_in(answer.conn, answer.user_id, answer.at, first_day, last_day)
    if review is None:
        return said
    return replace(said, calls=(*said.calls, say(answer.chat_id, *review)))


def _amount_apply(answer: _Answer) -> Outgoing | str:
    """This time's payment of a repeating bill."""
    conn, user_id, item_id = answer.conn, answer.user_id, answer.prompt.item_id
    states.lock_item(conn, user_id, item_id)
    if states.state_of(conn, user_id, item_id) == "dropped" or not line_facts.is_bill(conn, user_id, item_id):
        return "gone"
    payment = _payment_of(answer)
    if isinstance(payment, str):
        return payment
    key, paid_on = payment
    found = read_answers.amount(answer.text)
    if found is None:
        raise ValueError("no amount in the answer")
    value, currency = found
    actions.pay_bill_in(conn, user_id, item_id, answer.at, value, key, currency, paid_on)
    outbox_store.mark_stale(conn, user_id, [item_id], answer.at)
    return _amount_said(answer)


def _money_apply(answer: _Answer) -> Outgoing | str:
    """An amount typed from the view: of an entry, on today, or of a field of the record."""
    conn, user_id, item_id, prompt = answer.conn, answer.user_id, answer.prompt.item_id, answer.prompt
    states.lock_item(conn, user_id, item_id)
    if states.state_of(conn, user_id, item_id) != "open":
        return "gone"
    is_field = prompt.subject in callbacks.FIELDS
    # The record may have changed since the question: what it no longer takes would be asked again forever.
    takes_in = money_actions.fields_in if is_field else ledger.entry_types_in
    takes = takes_in(conn, user_id, item_id)
    if prompt.subject not in takes or prompt.seen != view_money.asked_as_in(conn, user_id, item_id):
        return "gone"
    found = read_answers.amount(answer.text)
    if found is None:
        raise ValueError("no amount in the answer")
    value, currency = found
    try:
        if is_field:
            money_actions.set_field_in(conn, user_id, item_id, answer.at, prompt.subject, value, currency)
        else:
            key = _entry_key(prompt)
            ledger.record_in(conn, user_id, item_id, answer.at, prompt.subject, value, key, currency)
    except AboveBalance:
        return _offer_above(answer, value)
    # Last, as `outbox` rows are locked last.
    outbox_store.mark_stale(conn, user_id, [item_id], answer.at)
    return _view(answer)


def _entry_key(prompt: prompts.Prompt) -> str:
    return f"tg:entry:{prompt.id}"


def _offer_above(answer: _Answer, amount: Decimal) -> Outgoing:
    offer = view_money.offer_above_in(answer.conn, answer.user_id, answer.prompt.item_id, answer.prompt.subject, amount)
    return Outgoing((say(answer.chat_id, *offer),))


def _money_said(answer: _Answer) -> Outgoing:
    """The view, or the offer again when the answer was above the balance and so wrote nothing."""
    conn, user_id, item_id, prompt = answer.conn, answer.user_id, answer.prompt.item_id, answer.prompt
    offered = prompt.subject in view_money_text.ABOVE_TYPES.values()
    if offered and not ledger.keyed_entry_in(conn, user_id, _entry_key(prompt)):
        amount, _ = read_answers.amount(answer.text)
        record = ledger.balance_in(conn, user_id, item_id)
        if states.state_of(conn, user_id, item_id) == "open" and amount > record.outstanding:
            return _offer_above(answer, amount)
    return _view(answer)


def _payment_of(answer: _Answer) -> tuple[str, date | None] | str:
    """The request key of the payment and its day, none for today; or the text that refuses it."""
    conn, user_id, item_id, prompt = answer.conn, answer.user_id, answer.prompt.item_id, answer.prompt
    if prompt.outbox_id is None:
        # Any payment since the question, a tick's or one of an older date too, or a skip.
        if line_facts.standing_count(conn, user_id, item_id) != prompt.seen:
            return "already"
        if item_taps.skipped_since(conn, user_id, item_id, prompt.created_at):
            return "gone"
        return _paid_key(answer), None
    if line_facts.ticked_completion(conn, user_id, prompt.outbox_id, item_id):
        return "already"
    check_day = item_taps.check_day(conn, user_id, prompt.outbox_id)
    # A payment made since would otherwise close the next date.
    if not check_day or line_facts.closing_on(conn, user_id, item_id, check_day) != prompt.seen:
        return "gone"
    count = line_facts.completion_count(conn, user_id, item_id)
    return line_facts.tick_key(prompt.outbox_id, item_id, count), check_day - timedelta(days=1)


def _paid_key(answer: _Answer) -> str:
    return f"tg:paid:{answer.prompt.id}"


def _amount_said(answer: _Answer) -> Outgoing:
    conn, user_id, item_id = answer.conn, answer.user_id, answer.prompt.item_id
    value, currency = read_answers.amount(answer.text)
    currency = currency or ledger.balance_in(conn, user_id, item_id).currency
    number, name = replies.money_words(value, currency)
    keyboard = []
    if completion_id := _paid_completion(answer):
        data = callbacks.pack(callbacks.UNDO_DONE, item_id, completion_id)
        keyboard = [[{"text": layout.say("undo"), "callback_data": data}]]
    said = layout.say("recorded", amount=number, currency=name)
    return Outgoing((say(answer.chat_id, said, keyboard),), redraw=True)


def _paid_completion(answer: _Answer) -> uuid.UUID | None:
    """The completion the answer's payment made, for its undo."""
    conn, user_id, item_id, outbox_id = answer.conn, answer.user_id, answer.prompt.item_id, answer.prompt.outbox_id
    if outbox_id:
        return line_facts.ticked_completion(conn, user_id, outbox_id, item_id)
    query = "SELECT id FROM completion WHERE user_id = %s AND item_id = %s AND request_key = %s"
    row = conn.execute(query, [user_id, item_id, f"ledger:{_paid_key(answer)}"]).fetchone()
    return row[0] if row else None


def _lines(answer: _Answer) -> tuple[Line, ...]:
    return messages.of_sent(answer.conn, answer.user_id, answer.prompt.sent_message_id, answer.at).lines


def _snooze_all_apply(answer: _Answer) -> Outgoing:
    conn, user_id = answer.conn, answer.user_id
    with as_user(conn, user_id):
        day, today = _day(answer)
        if day is None or day <= today:
            return _again(answer)
        live = [line.item_id for line in _lines(answer) if line.state == "live"]
    query = "SELECT snooze_revision FROM follow_up WHERE user_id = %s AND item_id = %s"
    refused = False
    for item_id in live:
        try:
            with as_user(conn, user_id):
                states.lock_item(conn, user_id, item_id)
                if item_taps.closed_since(conn, user_id, item_id, answer.prompt.created_at):
                    continue
                (revision,) = conn.execute(query, [user_id, item_id]).fetchone()
                if follow_up.snooze_in(conn, user_id, item_id, answer.at, "date", revision, day):
                    outbox_store.mark_stale(conn, user_id, [item_id], answer.at)
        except ValueError:
            # No instant is allowed from that day for this one; the others are still snoozed.
            refused = True
    with as_user(conn, user_id):
        said = _snooze_all_said(answer)
        if said.redraw:
            _use(answer)
        elif refused:
            return _again(answer)
    return said


def _snooze_all_said(answer: _Answer) -> Outgoing:
    """From the lines held to the answered day, so that a repeat says the same, and which live ones are not.
    Keep or drop is asked again for those due it.
    """
    conn, user_id = answer.conn, answer.user_id
    day, today = _day(answer)
    held, missed = [], []
    for line in _lines(answer):
        standing = follow_up.standing_snooze_in(conn, user_id, line.item_id, answer.at)
        if standing and _held_to(answer, line.item_id, day):
            held.append((line.item_id, standing))
        elif line.state == "live":
            missed.append(line.title)
    if not held:
        return _said(answer, layout.say("gone"))
    calls = [say(answer.chat_id, _snoozed_text(day, today))]
    if missed:
        calls.append(say(answer.chat_id, prompts.say("answer.not_snoozed", titles=", ".join(missed))))
    calls += [
        say(answer.chat_id, *item_taps.keep_or_drop(conn, user_id, item_id, standing.revision))
        for item_id, standing in held
        if standing.ask
    ]
    return Outgoing(tuple(calls), redraw=True)


def _held_to(answer: _Answer, item_id: uuid.UUID, day: date) -> bool:
    """Whether a snooze to `day` is what holds the item, not an earlier and longer one."""
    query = "SELECT paused_until FROM follow_up WHERE user_id = %s AND item_id = %s"
    (until,) = answer.conn.execute(query, [answer.user_id, item_id]).fetchone()
    try:
        # From `said_at`, so that a repeat a day later finds the same.
        wanted = follow_up.date_snooze_until(answer.conn, answer.user_id, item_id, answer.said_at, day)
    except ValueError:
        # No instant is allowed from that day, so this answer snoozed nothing here.
        return False
    return until == wanted


# The subject of the «Nuevo…» question of the held money: a new name with no item.
_HELD = "held"
# The kind of question each kind of part is asked with.
_PART_KINDS = {"trip": "trip", "pay_item": "pay_day"}
# The text of each question that names no item, and of each about an item.
_PLAIN_QUESTIONS = {
    "snooze": "ask.snooze_all_date", "trip": "ask.trip", "pay_day": "ask.pay_day",
    "new_name": "ask.new_name", "zone": "config.ask_zone",
    "hours": "week.ask_hours",
    "trip_days": "trip.ask",
}  # fmt: skip
_QUESTIONS = {
    "title": "ask.title", "snooze": "ask.snooze_date", "reschedule": "ask.new_date", "amount": "ask.amount",
    "note": "ask.note", "date": "ask.date",
}  # fmt: skip
# What each kind does with an answer, and how its reply is built again.
_KINDS = {
    "title": (_title_apply, _title_said),
    "note": (_note_apply, _view),
    "new_name": (_name_apply, _name_said),
    "date": (_date_apply, _view),
    "snooze": (_snooze_apply, _snooze_said),
    "reschedule": (_reschedule_apply, _moved_said),
    "trip": (_trip_apply, _trip_said),
    "pay_day": (_pay_day_apply, _part_said),
    "amount": (_amount_apply, _amount_said),
    "money": (_money_apply, _money_said),
    "setting": (_setting_apply, _setting_said),
    "zone": (_zone_apply, _zone_said),
    "hours": (_hours_said, _hours_said),
    "days": (_days_apply, _days_said),
    "trip_days": (_trip_days_apply, _trip_days_said),
}
