"""The buttons of reminders and of the morning check. Each calls an operation of its module and holds no rule."""

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from zlib import crc32

import psycopg

from brain import (
    callbacks,
    follow_up,
    follow_up_store,
    items,
    layout,
    ledger,
    line_facts,
    lists,
    messages,
    outbox_store,
    prompts,
    replies,
    settings,
    states,
    view_money_text,
    views,
)  # fmt: skip
from brain.calendar_store import zone_of
from brain.channel import Line, Message
from brain.db.session import as_user
from brain.errors import BalanceChanged, HasBalance, HeldOpen, NotFound
from brain.texts import texts

_REST = {callbacks.DONE_PAID: "paid", callbacks.DONE_FORGIVEN: "forgive"}
_CHOICES = {callbacks.SNOOZE_HOUR: "hour", callbacks.SNOOZE_LATER: "later", callbacks.SNOOZE_TOMORROW: "tomorrow"}
_DROPS = {callbacks.DROP: None, callbacks.DROP_KEEPING_BALANCE: "keep", callbacks.DROP_FORGIVING: "forgive"}
# The buttons that only work on an open item.
_NEED_OPEN = frozenset({
    *_DROPS, callbacks.ASK_TITLE, callbacks.ASK_SNOOZE_DATE, callbacks.ASK_NEW_DATE, callbacks.MORE, callbacks.KEEP,
    callbacks.SKIP, callbacks.SWAP_TURN,
})  # fmt: skip


def _to_day(text: str) -> date:
    return date.fromordinal(callbacks.to_int(text))


# What each part of a code is read with.
_PARTS = {
    callbacks.DONE: (callbacks.to_id, callbacks.to_int),
    callbacks.DONE_PAID: (callbacks.to_id, callbacks.to_int, callbacks.to_int),
    callbacks.DONE_FORGIVEN: (callbacks.to_id, callbacks.to_int, callbacks.to_int),
    callbacks.UNDO_DONE: (callbacks.to_id, callbacks.to_id),
    callbacks.KEEP_OPEN: (callbacks.to_id,),
    callbacks.SNOOZE: (callbacks.to_id, _CHOICES.__getitem__, callbacks.to_int),
    callbacks.UNDO_SNOOZE: (callbacks.to_id, callbacks.to_int),
    callbacks.SHOW_SNOOZE_ALL: (),
    callbacks.SNOOZE_ALL: (_CHOICES.__getitem__,),
    callbacks.MORE: (callbacks.to_id,),
    callbacks.BACK: (),
    callbacks.DROP: (callbacks.to_id,),
    callbacks.DROP_KEEPING_BALANCE: (callbacks.to_id,),
    callbacks.DROP_FORGIVING: (callbacks.to_id, callbacks.to_int),
    callbacks.UNDO_DROP: (callbacks.to_id,),
    callbacks.UNDO_NOTE: (callbacks.to_id, callbacks.to_id, callbacks.to_int),
    callbacks.ASK_TITLE: (callbacks.to_id,),
    callbacks.ASK_SNOOZE_DATE: (callbacks.to_id, callbacks.to_int),
    callbacks.ASK_SNOOZE_ALL_DATE: (),
    callbacks.ASK_NEW_DATE: (callbacks.to_id, callbacks.to_int),
    callbacks.KEEP: (callbacks.to_id, callbacks.to_int),
    callbacks.SKIP: (callbacks.to_id, _to_day),
    callbacks.SWAP_TURN: (callbacks.to_id, _to_day),
    callbacks.TICK: (callbacks.to_id, callbacks.to_id, callbacks.to_int, callbacks.to_int),
    callbacks.UNDO_TICK: (callbacks.to_id, callbacks.to_id, callbacks.to_int),
    callbacks.PAY_USUAL: (callbacks.to_id, callbacks.to_int, callbacks.to_cents, str),
    callbacks.OTHER_AMOUNT: (callbacks.to_id, callbacks.to_int),
}
# The buttons of a morning check: their first part is the outbox row and the second the item.
_CHECK_CODES = frozenset({callbacks.TICK, callbacks.UNDO_TICK})
CODES = frozenset(_PARTS)
# The buttons that are also on a message the bot sends itself, which no redraw reaches.
_ON_NOTICES = frozenset(
    {callbacks.UNDO_DONE, callbacks.UNDO_DROP, callbacks.UNDO_SNOOZE, callbacks.DROP, callbacks.UNDO_NOTE}
)
# The buttons of «¿Cuánto fue?» on a bill with a usual amount.
_BILL_CODES = frozenset({callbacks.PAY_USUAL, callbacks.OTHER_AMOUNT})
# The buttons of the question about money left: a tap on one takes them all off their message.
_MONEY_CODES = frozenset({*_REST, callbacks.KEEP_OPEN, callbacks.DROP_KEEPING_BALANCE, callbacks.DROP_FORGIVING})


@dataclass(frozen=True)
class Result:
    # Titles and amounts are kept out of `repr`.
    toast: str | None = field(default=None, repr=False)
    redraw: uuid.UUID | None = None  # an item whose message was marked for editing
    follow_ups: tuple[tuple[str, layout.Keyboard], ...] = field(default=(), repr=False)  # messages to send
    # What the buttons of the tapped message become; empty takes them off.
    keyboard: layout.Keyboard | None = field(default=None, repr=False)
    asks: tuple[prompts.Question, ...] = ()  # questions to send
    # Ready-made messages with their own buttons; unlike `follow_ups`, never a question about money left.
    notices: tuple[tuple[str, layout.Keyboard], ...] = field(default=(), repr=False)
    # What the tapped message becomes, in place of the view.
    screen: tuple[str, layout.Keyboard] | None = field(default=None, repr=False)
    refused: bool = False  # nothing was written and `notices` say why, so the tapped message keeps its buttons


def tap(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    at: datetime,
    code: str,
    parts: Sequence[str],
    message_id: str = "",
    shown: layout.Keyboard | None = None,
    sent_at: datetime | None = None,
) -> Result:
    """A tap that is refused writes nothing and still has the message drawn again. `message_id` is the chat's id of
    the tapped message, `shown` the buttons it has and `sent_at` when it was sent.
    """
    gone = Result(layout.say("gone"))
    try:
        readers = _PARTS[code]
        # The question about money asked by a tick also names its check.
        if code in _REST and len(parts) > len(readers):
            readers += (callbacks.to_id,)
        values = [read(part) for read, part in zip(readers, parts, strict=True)]
    except KeyError, ValueError, OverflowError:
        return gone
    match code:
        case callbacks.SHOW_SNOOZE_ALL:
            with as_user(conn, user_id):
                offered = follow_up.snooze_choices_in(conn, user_id, at)
            return Result(keyboard=layout.snooze_all_options(offered))
        case callbacks.SNOOZE_ALL:
            return _snooze_all(conn, user_id, at, values[0], message_id)
        case callbacks.KEEP_OPEN:
            return Result(keyboard=[])
        case callbacks.BACK:
            return _back(conn, user_id, at, message_id)
        case callbacks.ASK_SNOOZE_ALL_DATE:
            return _ask_day_for_all(conn, user_id, at, message_id)

    item_id = values[1] if code in _CHECK_CODES else values[0]

    def act() -> Result:
        if code in _NEED_OPEN and (refused := _not_open(conn, user_id, item_id)):
            return refused
        match code:
            case callbacks.TICK:
                outbox_id, _, count, day = values
                return _tick(conn, user_id, item_id, at, outbox_id, count, day)
            case callbacks.UNDO_TICK:
                return _undo_tick(conn, user_id, item_id, at, values[0])
            case callbacks.DONE_PAID | callbacks.DONE_FORGIVEN if len(values) > 3:
                _, count, seen, outbox_id = values
                return _tick(conn, user_id, item_id, at, outbox_id, count, rest=_REST[code], seen=seen)
            case callbacks.PAY_USUAL:
                return _pay_usual(conn, user_id, item_id, at, sent_at, *values[1:])
            case callbacks.OTHER_AMOUNT:
                if stale := _stale_bill(conn, user_id, item_id, values[1], sent_at):
                    return stale
                return _ask_amount(conn, user_id, item_id, line_facts.standing_count(conn, user_id, item_id))
            case callbacks.UNDO_DONE:
                ledger.undo_done_in(conn, user_id, item_id, values[1], at)
                return Result()
            case callbacks.SNOOZE:
                return _snooze(conn, user_id, item_id, at, values[1], values[2])
            case callbacks.UNDO_SNOOZE:
                return _undo_snooze(conn, user_id, item_id, at, values[1])
            case callbacks.ASK_TITLE:
                asked = prompts.say("ask.title", title=item_title(conn, user_id, item_id))
                return Result(asks=(prompts.Question("title", asked, item_id=item_id),))
            case callbacks.ASK_SNOOZE_DATE:
                if _revision(conn, user_id, item_id) != values[1]:
                    return gone
                asked = prompts.say("ask.snooze_date", title=item_title(conn, user_id, item_id))
                return Result(asks=(prompts.Question("snooze", asked, item_id=item_id, seen=values[1]),))
            case callbacks.ASK_NEW_DATE:
                if _revision(conn, user_id, item_id) != values[1]:
                    return gone
                # A done or a skip leaves the revision, and the question would move the next occurrence.
                # Telegram gives no date of a message it can no longer read: then a repeating item is refused.
                if not sent_at and follow_up_store.repeat_of(conn, user_id, item_id):
                    return gone
                if sent_at and (refused := closed_since(conn, user_id, item_id, sent_at)):
                    return Result(layout.say(refused), keyboard=[])
                # The bot's own notice keeps its buttons after a newer reminder. A reminder's are edited away.
                if (
                    sent_at
                    and not sent_id_of(conn, user_id, message_id)
                    and moved_on_since(conn, user_id, item_id, sent_at)
                ):
                    return Result(layout.say("gone"), keyboard=[])
                asked = prompts.say("ask.new_date", title=item_title(conn, user_id, item_id))
                question = prompts.Question("reschedule", asked, item_id=item_id, seen=values[1])
                return Result(asks=(question,), keyboard=[])
            case callbacks.MORE:
                return _more(conn, user_id, item_id, at, message_id)
            case callbacks.DROP | callbacks.DROP_KEEPING_BALANCE | callbacks.DROP_FORGIVING:
                return _drop(conn, user_id, item_id, at, _DROPS[code], *values[1:])
            case callbacks.UNDO_NOTE:
                return _undo_note(conn, user_id, item_id, at, values[1], values[2])
            case callbacks.UNDO_DROP:
                return Result() if ledger.undo_drop_in(conn, user_id, item_id, at) else gone
            case callbacks.KEEP:
                kept = _keep(conn, user_id, item_id, at, values[1])
                if not message_id or sent_id_of(conn, user_id, message_id):
                    return kept
                # The question of a third snooze is the bot's own: the reminder it answers is edited at once.
                return replace(kept, keyboard=None)
            case callbacks.SKIP:
                return Result() if follow_up.skip_once_in(conn, user_id, item_id, at, values[1]) else gone
            case callbacks.SWAP_TURN:
                if not follow_up.swap_turn_in(conn, user_id, item_id, at, values[1]):
                    return gone
                return Result(layout.say("swapped"))
            case _:
                return _done(conn, user_id, item_id, values[1], at, _REST.get(code), *values[2:])

    # Who waits for whom is locked before the item, as a drop takes the two.
    result = on_item(conn, user_id, item_id, at, act, waits=code in _DROPS)
    if code in _CHECK_CODES and shown is not None:
        return replace(result, keyboard=_check_buttons(conn, user_id, shown))
    # Keep or drop is answered once, so its buttons go as those of the money question do.
    if code in _MONEY_CODES | _BILL_CODES or code in (callbacks.KEEP, callbacks.ASK_NEW_DATE):
        return replace(result, keyboard=[])
    if code in _ON_NOTICES and not result.refused and message_id and not _was_sent(conn, user_id, message_id):
        # An undo that worked would otherwise show nothing on the message tapped.
        undo = code in (callbacks.UNDO_DONE, callbacks.UNDO_DROP, callbacks.UNDO_SNOOZE)
        toast = result.toast or (layout.say("undone") if undo else None)
        return replace(result, toast=toast, keyboard=[])
    return result


def note_hash(line: str) -> int:
    """What the undo of a note's line names, as the line itself does not fit a button."""
    return crc32(line.encode())


def _undo_note(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    handled_id: uuid.UUID,
    line_hash: int,
) -> Result:
    """The last line with that hash. The mark of the message that added it lets it work once, so a second tap never
    removes an older equal line.
    """
    gone = Result(layout.say("gone"))
    mark = prompts.get_in(conn, user_id, handled_id)
    if not mark or mark.kind != prompts.HANDLED or mark.used_at or mark.item_id != item_id:
        return gone
    query = "SELECT note FROM item WHERE user_id = %s AND id = %s"
    (note,) = conn.execute(query, [user_id, item_id]).fetchone()
    lines = (note or "").split("\n")
    found = [index for index, line in enumerate(lines) if note_hash(line) == line_hash]
    if not found:
        return gone
    del lines[found[-1]]
    items.edit_in(conn, user_id, item_id, at, note="\n".join(lines))
    prompts.use_in(conn, user_id, mark.id, at)
    return Result(prompts.say("answer.note_removed"))


def _was_sent(conn: psycopg.Connection, user_id: uuid.UUID, message_id: str) -> bool:
    with as_user(conn, user_id):
        return sent_id_of(conn, user_id, message_id) is not None


def sent_id_of(conn: psycopg.Connection, user_id: uuid.UUID, message_id: str) -> uuid.UUID | None:
    query = "SELECT id FROM sent_message WHERE user_id = %s AND channel = 'telegram' AND provider_message_id = %s"
    row = conn.execute(query, [user_id, message_id]).fetchone()
    return row[0] if row else None


def on_item(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    act: Callable[[], Result],
    waits: bool = False,
    other_id: uuid.UUID | None = None,
) -> Result:
    """One transaction: `act` under the item's lock, then its message marked for editing, unless the tap sets the
    buttons itself. `other_id` is a second item `act` changes.
    """
    with as_user(conn, user_id):
        if waits:
            follow_up_store.lock_waits(conn, user_id)
        try:
            # Before anything is read of the item, and outside the savepoint of a refused call.
            # Two items are locked in id order, so that the tapped one does not always go first.
            for locked_id in sorted({item_id, other_id} - {None}):
                states.lock_item(conn, user_id, locked_id)
            result = act()
        except HeldOpen as held:
            # Its «Volver» goes to `/guardado`, where the item that holds the money is listed.
            said = held_open_in(conn, user_id, held.item_id, [callbacks.HELD_LIST, "", "", "1"])
            result = Result(notices=(said,), refused=True)
        except ValueError, NotFound:
            result = Result(layout.say("gone"))
        if result.keyboard is not None:
            return result
        # Last, as `outbox` rows are locked last. It finds nothing for another user's item.
        outbox_store.mark_stale(conn, user_id, [item_id], at)
    return replace(result, redraw=item_id)


def held_open_in(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, place: Sequence[str]
) -> tuple[str, layout.Keyboard]:
    """That `item_id` already keeps the person's money, with the way to its view."""
    item = views.item_in(conn, user_id, item_id)
    names = {person.id: person.name for person in lists.entries_in(conn, user_id, "person", archived=True)}
    [name] = [names[person_id] for person_id, role in item.people if role == "counterparty"]
    return view_money_text.held_open(item_id, name, item.title, place)


def _not_open(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> Result | None:
    state = _state(conn, user_id, item_id)
    if state == "open":
        return None
    return Result(layout.say("already" if state == "done" else "gone"))


def _state(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> str:
    return conn.execute("SELECT state FROM item WHERE user_id = %s AND id = %s", [user_id, item_id]).fetchone()[0]


def closed_since(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, since: datetime) -> str | None:
    """The text that refuses what was asked at `since`, if a done or a skip has closed that occurrence."""
    if line_facts.is_bill(conn, user_id, item_id):
        closed = follow_up_store.money_answered(conn, user_id, item_id, since)
    else:
        closed = messages.done_since(conn, user_id, item_id, since, since)
    if closed:
        return "already"
    return "gone" if skipped_since(conn, user_id, item_id, since) else None


def moved_on_since(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, since: datetime) -> bool:
    """Whether a repeating item was reminded again after `since`: it may have moved on with nothing recorded."""
    repeats = follow_up_store.repeat_of(conn, user_id, item_id)
    return bool(repeats) and messages.superseded(conn, user_id, item_id, since)


def skipped_since(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, since: datetime) -> bool:
    query = "SELECT 1 FROM follow_up WHERE user_id = %s AND item_id = %s AND skipped_at >= %s"
    return conn.execute(query, [user_id, item_id, since]).fetchone() is not None


def _revision(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> int | None:
    query = "SELECT snooze_revision FROM follow_up WHERE user_id = %s AND item_id = %s"
    row = conn.execute(query, [user_id, item_id]).fetchone()
    return row[0] if row else None


def item_title(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> str:
    """Cut as a line's title is."""
    query = "SELECT title FROM item WHERE user_id = %s AND id = %s"
    (title,) = conn.execute(query, [user_id, item_id]).fetchone()
    limit = settings.registry.value(conn, user_id, "line_max_chars")
    return title if len(title) <= limit else title[: limit - 1] + "…"


def _sent_message(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, message_id: str) -> Message | None:
    """The tapped message as it should read now, if it is one the sender sent."""
    sent_id = sent_id_of(conn, user_id, message_id)
    return messages.of_sent(conn, user_id, sent_id, at) if sent_id else None


def _more(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, message_id: str) -> Result:
    message = _sent_message(conn, user_id, at, message_id)
    line = next((line for line in message.lines if line.item_id == item_id), None) if message else None
    if not line:
        return Result(layout.say("gone"))
    facts, _ = line_facts.facts(conn, user_id, message)
    offered = follow_up.snooze_choices_in(conn, user_id, at)
    return Result(keyboard=layout.options(line, facts[item_id], offered))


def _back(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, message_id: str) -> Result:
    with as_user(conn, user_id):
        message = _sent_message(conn, user_id, at, message_id)
        if not message or not message.lines:
            return Result(layout.say("gone"))
        facts, tick_counts = line_facts.facts(conn, user_id, message)
        _, keyboard = layout.render(message, facts, tick_counts, zone_of(conn, user_id))
    return Result(keyboard=keyboard)


def _ask_day_for_all(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, message_id: str) -> Result:
    """The message gets its own buttons back, and the question keeps which message it is."""
    back = _back(conn, user_id, at, message_id)
    if back.keyboard is None:
        return back
    with as_user(conn, user_id):
        sent_id = sent_id_of(conn, user_id, message_id)
    question = prompts.Question("snooze", prompts.say("ask.snooze_all_date"), sent_message_id=sent_id)
    return replace(back, asks=(question,))


def _drop(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    balance: str | None,
    seen: int | None = None,
) -> Result:
    count = line_facts.done_count(conn, user_id, item_id)
    try:
        dropped = ledger.drop_in(conn, user_id, item_id, f"tg:drop:{item_id}:{count}", at, balance, seen)
    except HasBalance as error:
        return Result(_changed_toast(error), follow_ups=(_drop_question(conn, user_id, item_id, error),))
    if not dropped.released:
        return Result()
    # shortcut: nothing stored says who was released, so a send that fails here loses this notice on the retry.
    titles = ", ".join(item_title(conn, user_id, each) for each in dropped.released)
    said = layout.say("released", title=item_title(conn, user_id, item_id), titles=titles)
    return Result(follow_ups=((said, []),))


def _keep(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, revision: int) -> Result:
    query = "SELECT snooze_revision FROM follow_up WHERE user_id = %s AND item_id = %s"
    row = conn.execute(query, [user_id, item_id]).fetchone()
    # A snooze since the question was asked has answered it.
    if not row or row[0] != revision:
        return Result(layout.say("gone"))
    follow_up.keep_in(conn, user_id, item_id, at)
    # No redraw: a question still live would get its buttons back.
    return Result(layout.say("kept"), keyboard=[])


def _done(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    count: int,
    at: datetime,
    rest: str | None,
    seen: int | None = None,
) -> Result:
    bill = line_facts.is_bill(conn, user_id, item_id)
    # The buttons about money left are not of a bill: it has no balance.
    if bill and rest:
        return Result(layout.say("gone"))
    if _state(conn, user_id, item_id) == "dropped":
        return Result(layout.say("gone"))
    already = Result(layout.say("already"))
    if line_facts.done_count(conn, user_id, item_id) != count:
        return already
    if bill:
        return _ask_bill(conn, user_id, item_id)
    return _record_done(conn, user_id, item_id, at, f"tg:done:{item_id}:{count}", count, rest, seen=seen)


def _ask_amount(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    seen: int,
    outbox_id: uuid.UUID | None = None,
) -> Result:
    """The amount of this time of a bill is asked in words. `seen` is the standing count, or with a check the day it
    closes.
    """
    asked = prompts.say("ask.amount", title=item_title(conn, user_id, item_id))
    question = prompts.Question("amount", asked, item_id=item_id, seen=seen, outbox_id=outbox_id)
    return Result(asks=(question,))


def _ask_bill(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID) -> Result:
    """The «✓» of a bill: its usual amount is a button. Without one the amount is asked in words."""
    record = ledger.balance_in(conn, user_id, item_id)
    if record.usual_amount is None:
        return _ask_amount(conn, user_id, item_id, line_facts.standing_count(conn, user_id, item_id))
    # All of them, undone ones too: after «Deshacer» the standing count would name the same payment again.
    count = str(line_facts.completion_count(conn, user_id, item_id))
    cents = str(int(record.usual_amount * 100))
    usual = callbacks.pack(callbacks.PAY_USUAL, item_id, count, cents, record.currency)
    other = callbacks.pack(callbacks.OTHER_AMOUNT, item_id, count)
    row = [
        {"text": replies.money_text(record.usual_amount, record.currency), "callback_data": usual},
        {"text": view_money_text.say("other_amount"), "callback_data": other},
    ]
    asked = prompts.say("ask.amount", title=item_title(conn, user_id, item_id))
    return Result(notices=((asked, [row]),))


def _stale_bill(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, count: int, sent_at: datetime | None
) -> Result | None:
    """What refuses a button of «¿Cuánto fue?» sent at `sent_at`."""
    if _state(conn, user_id, item_id) == "dropped" or not line_facts.is_bill(conn, user_id, item_id):
        return Result(layout.say("gone"))
    if line_facts.completion_count(conn, user_id, item_id) != count:
        return Result(layout.say("already"))
    # A skip adds no completion. Without the date of the message it cannot be ruled out.
    if not sent_at or skipped_since(conn, user_id, item_id, sent_at):
        return Result(layout.say("gone"))
    return None


def _pay_usual(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    sent_at: datetime | None,
    count: int,
    amount: Decimal,
    currency: str,
) -> Result:
    """This time's payment of a bill, of the amount its button showed."""
    if stale := _stale_bill(conn, user_id, item_id, count, sent_at):
        return stale
    key = f"tg:bill:{item_id}:{count}"
    paid = ledger.record_in(conn, user_id, item_id, at, "occurrence_payment", amount, key, currency)
    if not paid.new:
        return Result(layout.say("already"))
    number, name = replies.money_words(amount, currency)
    data = callbacks.pack(callbacks.UNDO_DONE, item_id, paid.completion_id)
    undo = [[{"text": layout.say("undo"), "callback_data": data}]]
    return Result(notices=((layout.say("recorded", amount=number, currency=name), undo),))


def check_day(conn: psycopg.Connection, user_id: uuid.UUID, outbox_id: uuid.UUID) -> date | None:
    """The day of the morning check an outbox row sends, if it sends one."""
    query = (
        "SELECT c.day FROM outbox AS o JOIN daily_check AS c ON c.user_id = o.user_id AND c.id = o.daily_check_id"
        " WHERE o.user_id = %s AND o.id = %s"
    )
    row = conn.execute(query, [user_id, outbox_id]).fetchone()
    return row[0] if row else None


def done_by_words(conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, key: str) -> Result:
    """The «✓» of an open item said in words, under its lock: `key` stands where the button has the count.
    An empty result is a done that was written.
    """
    count = line_facts.done_count(conn, user_id, item_id)
    if line_facts.is_bill(conn, user_id, item_id):
        return _ask_bill(conn, user_id, item_id)
    return _record_done(conn, user_id, item_id, at, key, count, None)


def _record_done(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    key: str,
    count: int,
    rest: str | None,
    done_on: date | None = None,
    outbox_id: uuid.UUID | None = None,
    seen: int | None = None,
) -> Result:
    """`count` and `outbox_id` are for the buttons of the question about money left."""
    already = Result(layout.say("already"))
    # Read before the done, which closes the balance it records.
    left = ledger.balance_in(conn, user_id, item_id) if rest else None
    try:
        done = ledger.done_in(conn, user_id, item_id, key, at, done_on, rest, seen)
    except HasBalance as error:
        parts = (item_id, count, ledger.revision_in(conn, user_id, item_id))
        parts += (outbox_id,) if outbox_id else ()
        asked = _money_question(conn, user_id, item_id, parts, error)
        return Result(_changed_toast(error), follow_ups=(asked,))
    if done is None:
        return already if _state(conn, user_id, item_id) == "done" else Result(layout.say("gone"))
    if not done.new:
        return already
    if not left:
        return Result()
    number, name = replies.money_words(left.outstanding, left.currency)
    return Result(layout.say("recorded", amount=number, currency=name))


def _tick(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    outbox_id: uuid.UUID,
    count: int,
    day: int | None = None,
    rest: str | None = None,
    seen: int | None = None,
) -> Result:
    """Done on the day before the check. `day` is what the tick button would close; the money question has none."""
    gone = Result(layout.say("gone"))
    of_check = check_day(conn, user_id, outbox_id)
    if not of_check:
        return gone
    if line_facts.is_bill(conn, user_id, item_id):
        # The buttons about money left are not of a bill.
        if rest:
            return gone
        if line_facts.ticked_completion(conn, user_id, outbox_id, item_id):
            return Result(layout.say("already"))
        if _state(conn, user_id, item_id) != "open" or line_facts.closing_on(conn, user_id, item_id, of_check) != day:
            return gone
        return _ask_amount(conn, user_id, item_id, day, outbox_id)
    # The count only makes the key: today's done changes it and must not refuse the tick.
    key = line_facts.tick_key(outbox_id, item_id, count)
    if line_facts.has_tick(conn, user_id, key):
        return Result(layout.say("already"))
    if _state(conn, user_id, item_id) != "open":
        return gone
    if day is not None and line_facts.closing_on(conn, user_id, item_id, of_check) != day:
        return gone
    done_on = of_check - timedelta(days=1)
    return _record_done(conn, user_id, item_id, at, key, count, rest, done_on, outbox_id, seen)


def _undo_tick(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, outbox_id: uuid.UUID
) -> Result:
    completion_id = line_facts.ticked_completion(conn, user_id, outbox_id, item_id)
    if not completion_id:
        return Result(layout.say("gone"))
    ledger.undo_done_in(conn, user_id, item_id, completion_id, at)
    return Result()


def _check_buttons(conn: psycopg.Connection, user_id: uuid.UUID, shown: layout.Keyboard) -> layout.Keyboard:
    """The buttons of a check drawn again: the same items, each closing the day its button named."""
    days, lines = {}, []
    with as_user(conn, user_id):
        for button in (button for row in shown for button in row):
            code, parts = callbacks.unpack(button.get("callback_data", ""))
            if code not in _CHECK_CODES:
                continue
            outbox_id, item_id = callbacks.to_id(parts[0]), callbacks.to_id(parts[1])
            days[item_id] = callbacks.to_int(parts[-1])
            title = item_title(conn, user_id, item_id)
            lines.append(Line(item_id, outbox_id, "check", title, "live", None, 1, (), ()))
        message = Message("check", tuple(lines), False)
        facts, tick_counts = line_facts.facts(conn, user_id, message)
        _, keyboard = layout.render(message, facts, tick_counts, zone_of(conn, user_id), days)
    return keyboard


def _snooze(
    conn: psycopg.Connection,
    user_id: uuid.UUID,
    item_id: uuid.UUID,
    at: datetime,
    choice: str,
    revision: int,
) -> Result:
    # «Más tarde» stops being offered as the day ends.
    if choice not in follow_up.snooze_choices_in(conn, user_id, at):
        return Result(layout.say("gone"))
    snoozed = follow_up.snooze_in(conn, user_id, item_id, at, choice, revision)
    toast = None
    if not snoozed:
        snoozed = follow_up.standing_snooze_in(conn, user_id, item_id, at)
        if not snoozed:
            return Result(layout.say("gone"))
        toast = layout.say("state_snoozed")
    asked = (_question(conn, user_id, item_id, snoozed.revision),) if snoozed.ask else ()
    return Result(toast, follow_ups=asked)


def _undo_snooze(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, at: datetime, revision: int
) -> Result:
    query = "SELECT snooze_count FROM follow_up WHERE user_id = %s AND item_id = %s"
    row = conn.execute(query, [user_id, item_id]).fetchone()
    # The pause before is not kept: undoing a second snooze leaves the item not snoozed.
    before = follow_up.Snoozed(None, max((row[0] if row else 0) - 1, 0), revision, False)
    if not follow_up.undo_snooze_in(conn, user_id, item_id, at, before):
        return Result(layout.say("gone"))
    return Result()


def _snooze_all(conn: psycopg.Connection, user_id: uuid.UUID, at: datetime, choice: str, message_id: str) -> Result:
    """Every line of the tapped message still live, each in a transaction of its own, as an edit of the message
    locks the same `outbox` rows.
    """
    gone = Result(layout.say("gone"))
    with as_user(conn, user_id):
        if choice not in follow_up.snooze_choices_in(conn, user_id, at):
            return gone
        message = _sent_message(conn, user_id, at, message_id)
        if not message:
            return gone
    query = "SELECT snooze_revision FROM follow_up WHERE user_id = %s AND item_id = %s"
    done = []
    for item_id in [line.item_id for line in message.lines if line.state == "live"]:

        def act(item_id=item_id) -> Result:
            (revision,) = conn.execute(query, [user_id, item_id]).fetchone()
            return _snooze(conn, user_id, item_id, at, choice, revision)

        done.append(on_item(conn, user_id, item_id, at, act))
    if not done:
        return gone
    return Result(redraw=done[0].redraw, follow_ups=tuple(each for result in done for each in result.follow_ups))


def _question(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, revision: int
) -> tuple[str, layout.Keyboard]:
    """Keep or drop, as the line of a question reads."""
    title = item_title(conn, user_id, item_id)
    buttons = [
        _button("keep", callbacks.KEEP, item_id, revision),
        _button("other_date", callbacks.ASK_NEW_DATE, item_id, revision),
        _button("drop", callbacks.DROP, item_id),
    ]
    return f"{title}\n{layout.say('ask')}", [buttons]


def _money_question(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, parts: tuple, error: HasBalance
) -> tuple[str, layout.Keyboard]:
    """What happens to the money of an item being done."""
    direction = ledger.balance_in(conn, user_id, item_id).direction
    buttons = [_button("returned" if direction == "held" else "paid", callbacks.DONE_PAID, *parts)]
    buttons += _forgive_button(direction, callbacks.DONE_FORGIVEN, *parts)
    buttons.append(_button("not_close", callbacks.KEEP_OPEN, item_id))
    return _money_left(error), [buttons]


def _drop_question(
    conn: psycopg.Connection, user_id: uuid.UUID, item_id: uuid.UUID, error: HasBalance
) -> tuple[str, layout.Keyboard]:
    """What happens to the money of an item being dropped."""
    direction = ledger.balance_in(conn, user_id, item_id).direction
    buttons = [_button("keep_money", callbacks.DROP_KEEPING_BALANCE, item_id)]
    revision = ledger.revision_in(conn, user_id, item_id)
    buttons += _forgive_button(direction, callbacks.DROP_FORGIVING, item_id, revision)
    return _money_left(error), [buttons]


def _forgive_button(direction: str, code: str, *parts: uuid.UUID | int) -> list[layout.Button]:
    # Money held for someone is not forgiven.
    if direction == "held":
        return []
    return [_button("forgave" if direction == "owed" else "forgiven", code, *parts)]


def _changed_toast(error: HasBalance) -> str | None:
    return texts.render("money.changed") if isinstance(error, BalanceChanged) else None


def _money_left(error: HasBalance) -> str:
    number, name = replies.money_words(error.left, error.currency)
    return layout.say("money_left", amount=number, currency=name)


def _button(name: str, code: str, *parts: uuid.UUID | int) -> layout.Button:
    return {"text": layout.say(name), "callback_data": callbacks.pack(code, *parts)}
