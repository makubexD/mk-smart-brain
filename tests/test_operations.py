"""What holds for the operations of every module."""

import uuid
from contextlib import nullcontext
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from psycopg.conninfo import make_conninfo

from brain import (
    accounts,
    availability,
    capture,
    delivery,
    follow_up,
    follow_up_store,
    items,
    ledger,
    lists,
    schedule,
    states,
    views,
)
from brain.db.session import as_user, connect
from conftest import PASSWORDS, USER_A, USER_B
from seed import AT, row_id

ITEM, OTHER = row_id(USER_A, "item"), row_id(USER_A, "other item")
PERSON, CATEGORY = row_id(USER_A, "person"), row_id(USER_A, "category")
COMPLETION = row_id(USER_A, "completion")
ENTRY = row_id(USER_A, "ledger_entry")
TRIP = row_id(USER_A, "trip")
PART = row_id(USER_A, "capture_part")
NAIVE = datetime(2026, 1, 1)


@pytest.fixture
def conn(seeded_database):
    with connect(make_conninfo(seeded_database, user="app", password=PASSWORDS["app"])) as conn:
        yield conn


# Read only by an operation that gets past its user check.
CALENDAR = schedule.Calendar(ZoneInfo("America/Lima"), schedule.PRESET, (), (), {})


# Each `_in` operation, with arguments that would work inside user A's transaction.
INSIDE = {
    "ledger.has_money_in": lambda c: ledger.has_money_in(c, USER_A, ITEM),
    "accounts.set_timezone_in": lambda c: accounts.set_timezone_in(c, USER_A, "Europe/Madrid", AT),
    "follow_up.yesterday_open_in": lambda c: follow_up.yesterday_open_in(c, USER_A, AT),
    "follow_up.set_pace_in": lambda c: follow_up.set_pace_in(c, USER_A, ITEM, AT, 1, "day"),
    "follow_up.set_on_ignore_in": lambda c: follow_up.set_on_ignore_in(c, USER_A, ITEM, AT, "never"),
    "follow_up.set_repeat_in": lambda c: follow_up.set_repeat_in(c, USER_A, ITEM, AT, 1, "day"),
    "follow_up.skip_once_in": lambda c: follow_up.skip_once_in(c, USER_A, ITEM, AT, AT.date()),
    "follow_up.reschedule_in": lambda c: follow_up.reschedule_in(c, USER_A, ITEM, AT, AT.date()),
    "follow_up.set_turn_in": lambda c: follow_up.set_turn_in(c, USER_A, ITEM, AT, 7),
    "follow_up.swap_turn_in": lambda c: follow_up.swap_turn_in(c, USER_A, ITEM, AT, AT.date()),
    "follow_up.set_wait_in": lambda c: follow_up.set_wait_in(c, USER_A, ITEM, AT, OTHER),
    "follow_up.rhythm_in": lambda c: follow_up.rhythm_in(c, USER_A, ITEM),
    "follow_up.next_reminder_in": lambda c: follow_up.next_reminder_in(c, USER_A, ITEM),
    "follow_up.snooze_choices_in": lambda c: follow_up.snooze_choices_in(c, USER_A, AT),
    "follow_up.snooze_in": lambda c: follow_up.snooze_in(c, USER_A, ITEM, AT, "hour", 0),
    "follow_up.undo_snooze_in": lambda c: follow_up.undo_snooze_in(
        c, USER_A, ITEM, AT, follow_up.Snoozed(None, 0, 1, False)
    ),
    "follow_up.keep_in": lambda c: follow_up.keep_in(c, USER_A, ITEM, AT),
    "follow_up.owed_in": lambda c: follow_up.owed_in(c, USER_A, ITEM, AT),
    "lists.add_in": lambda c: lists.add_in(c, USER_A, "category", "x"),
    "lists.seed_categories_in": lambda c: lists.seed_categories_in(c, USER_A, AT),
    "lists.rename_in": lambda c: lists.rename_in(c, USER_A, "category", CATEGORY, "x"),
    "lists.set_words_in": lambda c: lists.set_words_in(c, USER_A, "category", CATEGORY, []),
    "lists.entries_in": lambda c: lists.entries_in(c, USER_A, "category"),
    "lists.match_in": lambda c: lists.match_in(c, USER_A, "category", "x"),
    "lists.remove_category_in": lambda c: lists.remove_category_in(c, USER_A, CATEGORY),
    "lists.archive_in": lambda c: lists.archive_in(c, USER_A, "person", PERSON, AT),
    "lists.restore_in": lambda c: lists.restore_in(c, USER_A, "person", PERSON),
    "lists.edit_person_in": lambda c: lists.edit_person_in(c, USER_A, PERSON, note="x"),
    "items.create_in": lambda c: items.create_in(c, USER_A, AT, "x"),
    "capture.capture_in": lambda c: capture.capture_in(c, USER_A, AT, "x", "telegram", 1),
    "capture.remove_part_in": lambda c: capture.remove_part_in(c, USER_A, PART, AT),
    "capture.confirm_part_in": lambda c: capture.confirm_part_in(c, USER_A, PART, AT),
    "follow_up_store.recompute_in": lambda c: follow_up_store.recompute_in(c, USER_A, AT),
    "items.edit_in": lambda c: items.edit_in(c, USER_A, ITEM, AT, note="x"),
    "items.set_date_in": lambda c: items.set_date_in(c, USER_A, ITEM, AT, "due", None),
    "items.add_person_in": lambda c: items.add_person_in(c, USER_A, ITEM, AT, PERSON, "for"),
    "items.remove_person_in": lambda c: items.remove_person_in(c, USER_A, ITEM, AT, PERSON, "with"),
    "items.link_in": lambda c: items.link_in(c, USER_A, ITEM, AT, OTHER),
    "items.unlink_in": lambda c: items.unlink_in(c, USER_A, ITEM, AT, OTHER),
    "states.done_in": lambda c: states.done_in(c, USER_A, ITEM, "k1", AT),
    "states.drop_in": lambda c: states.drop_in(c, USER_A, ITEM, AT),
    "states.undo_done_in": lambda c: states.undo_done_in(c, USER_A, ITEM, COMPLETION, AT),
    "states.undo_drop_in": lambda c: states.undo_drop_in(c, USER_A, ITEM, AT),
    "states.set_note_in": lambda c: states.set_note_in(c, USER_A, COMPLETION, "x"),
    "ledger.set_money_in": lambda c: ledger.set_money_in(c, USER_A, ITEM, AT, "advance"),
    "ledger.remove_money_in": lambda c: ledger.remove_money_in(c, USER_A, ITEM, AT),
    "ledger.record_in": lambda c: ledger.record_in(c, USER_A, ITEM, AT, "principal", 1, "k1"),
    "ledger.reverse_in": lambda c: ledger.reverse_in(c, USER_A, ENTRY, AT, "k1"),
    "ledger.history_in": lambda c: ledger.history_in(c, USER_A, ITEM),
    "ledger.balance_in": lambda c: ledger.balance_in(c, USER_A, ITEM),
    "ledger.open_balances_in": lambda c: ledger.open_balances_in(c, USER_A),
    "ledger.totals_in": lambda c: ledger.totals_in(c, USER_A),
    "ledger.open_with_in": lambda c: ledger.open_with_in(c, USER_A, PERSON, "owe"),
    "ledger.done_in": lambda c: ledger.done_in(c, USER_A, ITEM, "k1", AT),
    "ledger.drop_in": lambda c: ledger.drop_in(c, USER_A, ITEM, "k1", AT),
    "ledger.undo_done_in": lambda c: ledger.undo_done_in(c, USER_A, ITEM, COMPLETION, AT),
    "ledger.undo_drop_in": lambda c: ledger.undo_drop_in(c, USER_A, ITEM, AT),
    "delivery.next_group_in": lambda c: delivery.next_group_in(c, USER_A, AT, CALENDAR),
    "delivery.pending_in": lambda c: delivery.pending_in(c, USER_A),
    "delivery.failed_in": lambda c: delivery.failed_in(c, USER_A),
    "delivery.retry_in": lambda c: delivery.retry_in(c, USER_A, ITEM, AT),
    "views.get_in": lambda c: views.get_in(c, USER_A, ITEM),
    "views.listing_in": lambda c: views.listing_in(c, USER_A, AT),
    "views.today_in": lambda c: views.today_in(c, USER_A, AT),
    "views.count_in": lambda c: views.count_in(c, USER_A),
    "views.count_today_in": lambda c: views.count_today_in(c, USER_A, AT),
    "availability.set_blocks_in": lambda c: availability.set_blocks_in(c, USER_A, AT, "work", []),
    "availability.seed_week_in": lambda c: availability.seed_week_in(c, USER_A, AT),
    "availability.add_day_in": lambda c: availability.add_day_in(c, USER_A, AT, "off", AT.date()),
    "availability.remove_day_in": lambda c: availability.remove_day_in(c, USER_A, AT, ITEM),
    "availability.add_trip_in": lambda c: availability.add_trip_in(c, USER_A, AT, AT.date(), AT.date()),
    "availability.edit_trip_in": lambda c: availability.edit_trip_in(c, USER_A, AT, TRIP, AT.date(), AT.date()),
    "availability.remove_trip_in": lambda c: availability.remove_trip_in(c, USER_A, AT, TRIP),
    "availability.set_moment_in": lambda c: availability.set_moment_in(c, USER_A, AT, ITEM, None),
    "availability.set_needs_home_in": lambda c: availability.set_needs_home_in(c, USER_A, AT, ITEM, True),
    "availability.item_rules_in": lambda c: availability.item_rules_in(c, USER_A, ITEM),
    "availability.week_in": lambda c: availability.week_in(c, USER_A, AT, {}),
    "availability.coming_trip_in": lambda c: availability.coming_trip_in(c, USER_A, AT, TRIP),
    "availability.remove_coming_day_in": lambda c: availability.remove_coming_day_in(c, USER_A, AT, ITEM),
    "availability.replace_blocks_in": lambda c: availability.replace_blocks_in(c, USER_A, AT, "work", [], ""),
    "availability.review_in": lambda c: availability.review_in(c, USER_A, AT, TRIP),
    "availability.load_calendar_in": lambda c: availability.load_calendar_in(c, USER_A, AT, {}),
}


@pytest.mark.parametrize("current", [None, USER_B], ids=["no transaction", "another user"])
@pytest.mark.parametrize("call", INSIDE.values(), ids=INSIDE)
def test_an_operation_outside_its_users_transaction_raises(conn, call, current):
    with pytest.raises(RuntimeError, match="as_user"), as_user(conn, current) if current else nullcontext():
        call(conn)


@pytest.mark.parametrize(
    "call",
    [
        lambda c: capture.capture(c, USER_A, NAIVE, "x", "telegram", 1),
        lambda c: capture.remove_part(c, USER_A, PART, NAIVE),
        lambda c: capture.confirm_part(c, USER_A, PART, NAIVE),
        lambda c: items.create(c, USER_A, NAIVE, "x"),
        lambda c: items.edit(c, USER_A, ITEM, NAIVE, note="x"),
        lambda c: states.drop(c, USER_A, ITEM, NAIVE),
        lambda c: states.undo_done(c, USER_A, ITEM, COMPLETION, NAIVE),
        lambda c: states.undo_drop(c, USER_A, ITEM, NAIVE),
        lambda c: lists.archive(c, USER_A, "person", PERSON, NAIVE),
        lambda c: views.listing(c, USER_A, NAIVE),
        lambda c: views.today(c, USER_A, NAIVE),
        lambda c: views.count_today(c, USER_A, NAIVE),
        lambda c: ledger.set_money(c, USER_A, ITEM, NAIVE, "advance"),
        lambda c: ledger.remove_money(c, USER_A, ITEM, NAIVE),
        lambda c: follow_up.owed(c, USER_A, ITEM, NAIVE),
        lambda c: follow_up.yesterday_open(c, USER_A, NAIVE),
        lambda c: follow_up.snooze_choices(c, USER_A, NAIVE),
        lambda c: follow_up.snooze(c, USER_A, ITEM, NAIVE, "hour", 0),
        lambda c: follow_up.undo_snooze(c, USER_A, ITEM, NAIVE, follow_up.Snoozed(None, 0, 1, False)),
        lambda c: follow_up.keep(c, USER_A, ITEM, NAIVE),
        lambda c: ledger.record(c, USER_A, ITEM, NAIVE, "principal", 1, "k1"),
        lambda c: ledger.reverse(c, USER_A, ENTRY, NAIVE, "k1"),
        lambda c: ledger.done(c, USER_A, ITEM, "k1", NAIVE),
        lambda c: ledger.drop(c, USER_A, ITEM, "k1", NAIVE),
        lambda c: ledger.undo_done(c, USER_A, ITEM, COMPLETION, NAIVE),
        lambda c: ledger.undo_drop(c, USER_A, ITEM, NAIVE),
        lambda c: availability.set_blocks(c, USER_A, NAIVE, "work", []),
        lambda c: availability.add_day(c, USER_A, NAIVE, "off", AT.date()),
        lambda c: availability.remove_day(c, USER_A, NAIVE, ITEM),
        lambda c: availability.add_trip(c, USER_A, NAIVE, AT.date(), AT.date()),
        lambda c: availability.edit_trip(c, USER_A, NAIVE, TRIP, AT.date(), AT.date()),
        lambda c: availability.remove_trip(c, USER_A, NAIVE, TRIP),
        lambda c: availability.set_moment(c, USER_A, NAIVE, ITEM, None),
        lambda c: availability.set_needs_home(c, USER_A, NAIVE, ITEM, True),
        lambda c: availability.week(c, USER_A, NAIVE, {}),
        lambda c: availability.review(c, USER_A, NAIVE, TRIP),
        lambda c: availability.load_calendar(c, USER_A, NAIVE, {}),
        lambda c: accounts.set_timezone(c, USER_A, "Europe/Madrid", NAIVE),
        lambda c: follow_up.set_pace(c, USER_A, ITEM, NAIVE, 1, "day"),
        lambda c: follow_up.set_on_ignore(c, USER_A, ITEM, NAIVE, "never"),
        lambda c: follow_up.set_turn(c, USER_A, ITEM, NAIVE, 7),
        lambda c: follow_up.swap_turn(c, USER_A, ITEM, NAIVE, AT.date()),
        lambda c: follow_up.set_wait(c, USER_A, ITEM, NAIVE, OTHER),
        lambda c: follow_up.recompute(c, USER_A, NAIVE),
        lambda c: follow_up.set_repeat(c, USER_A, ITEM, NAIVE, 1, "day"),
        lambda c: follow_up.skip_once(c, USER_A, ITEM, NAIVE, AT.date()),
        lambda c: follow_up.reschedule(c, USER_A, ITEM, NAIVE, AT.date()),
        lambda c: delivery.next_group(c, USER_A, NAIVE, CALENDAR),
        lambda c: delivery.retry(c, USER_A, ITEM, NAIVE),
    ],
    ids=[
        "capture",
        "remove part",
        "confirm part",
        "create",
        "edit",
        "drop",
        "undo done",
        "undo drop",
        "archive",
        "list",
        "today",
        "count today",
        "set money",
        "remove money",
        "owed",
        "yesterday open",
        "snooze choices",
        "snooze",
        "undo snooze",
        "keep",
        "record",
        "reverse",
        "money done",
        "money drop",
        "money undo done",
        "money undo drop",
        "set blocks",
        "add day",
        "remove day",
        "add trip",
        "edit trip",
        "remove trip",
        "set moment",
        "set needs home",
        "week",
        "review",
        "load calendar",
        "set timezone",
        "set pace",
        "set on ignore",
        "set turn",
        "swap turn",
        "set wait",
        "recompute",
        "set repeat",
        "skip once",
        "reschedule",
        "next group",
        "retry a message",
    ],
)
def test_an_instant_without_a_zone_is_refused(conn, call):
    with pytest.raises(ValueError, match="time zone"):
        call(conn)


UNSTORABLE = ["SECRET\0", "SECRET\ud83d", "SECRET" * 2000]


@pytest.mark.parametrize("text", UNSTORABLE, ids=["nul", "surrogate", "too long"])
@pytest.mark.parametrize(
    "call",
    [
        lambda c, text: lists.add(c, USER_A, "person", text),
        lambda c, text: lists.add(c, USER_A, "person", "x", [text]),
        lambda c, text: lists.edit_person(c, USER_A, PERSON, note=text),
        lambda c, text: items.create(c, USER_A, AT, text),
        lambda c, text: capture.capture(c, USER_A, AT, text, "telegram", 1),
        lambda c, text: items.create(c, USER_A, AT, "x", note=text),
        lambda c, text: items.create(c, USER_A, AT, "x", source_text=text),
        lambda c, text: items.create(c, USER_A, AT, "x", source_key=text),
        lambda c, text: states.done(c, USER_A, ITEM, text, AT),
        lambda c, text: states.set_note(c, USER_A, COMPLETION, text),
        lambda c, text: ledger.done(c, USER_A, ITEM, text, AT),
        lambda c, text: ledger.drop(c, USER_A, ITEM, text, AT),
        lambda c, text: availability.add_day(c, USER_A, AT, "off", AT.date(), note=text),
        lambda c, text: availability.add_trip(c, USER_A, AT, AT.date(), AT.date(), text),
        lambda c, text: availability.edit_trip(c, USER_A, AT, TRIP, AT.date(), AT.date(), text),
    ],
    ids=[
        "name",
        "word",
        "detail",
        "title",
        "message",
        "note",
        "source text",
        "source key",
        "request key",
        "completion note",
        "money done",
        "money drop",
        "day note",
        "trip name",
        "edited trip name",
    ],
)
def test_a_text_that_cannot_be_stored_is_refused_without_quoting_it(conn, call, text):
    with pytest.raises(ValueError) as raised:
        call(conn, text)

    assert type(raised.value) is ValueError
    assert "SECRET" not in repr(raised.value)


def test_an_entry_takes_only_so_many_words(conn):
    words = [f"w{number}" for number in range(lists.MAX_WORDS + 1)]
    lists.add(conn, USER_A, "person", "x", words[:-1])

    with pytest.raises(ValueError):
        lists.add(conn, USER_A, "person", "y", words)


def test_extra_spaces_do_not_matter(conn):
    person = lists.add(conn, USER_A, "person", "Juan  Pérez")

    assert lists.match(conn, USER_A, "person", " juan \t perez") == [person]
    with pytest.raises(ValueError):
        lists.add(conn, USER_A, "category", " casa ")


def test_punctuation_around_a_title_does_not_hide_a_mention(conn):
    asked = items.create(conn, USER_A, AT, "¿Renovar DNI?").item_id
    other = items.create(conn, USER_A, AT, "Fotos antes de renovar dni, urgente").item_id

    assert [item.id for item in views.get(conn, USER_A, asked).mentions] == [other]


@pytest.mark.parametrize("zone", ["CET", "EET", "MET", "WET"])
def test_a_zone_the_database_reads_differently_is_refused(conn, zone):
    with pytest.raises(ValueError):
        accounts.set_timezone(conn, USER_A, zone, AT)


def test_logging_a_result_gives_away_no_text(conn):
    person = lists.add(conn, USER_A, "person", "SECRETNAME", ["SECRETWORD"])
    lists.edit_person(conn, USER_A, person, phone="SECRETPHONE", telegram_username="SECRETUSER", note="SECRETNOTE")
    item_id = items.create(conn, USER_A, AT, "SECRETTITLE", note="SECRETNOTE", people=[(person, "for")]).item_id
    done = states.done(conn, USER_A, item_id, str(uuid.uuid4()), AT)
    states.set_note(conn, USER_A, done.completion_id, "SECRETDONE")

    assert "SECRET" not in repr(views.get(conn, USER_A, item_id))
    assert "SECRET" not in repr(capture.capture(conn, USER_A, AT, "llamar a SECRETNAME urgente", "telegram", 1))
