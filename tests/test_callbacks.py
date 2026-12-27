import uuid

import pytest

from brain import callbacks
from brain.callbacks import pack, to_id, to_int, unpack

ITEM = uuid.UUID("ffffffff-ffff-ffff-ffff-ffffffffffff")
OTHER = uuid.UUID("12345678-1234-5678-1234-567812345678")
COUNT = 999_999
DAY = 3_000_000
HASH = 4_294_967_295

# Every code with the longest parts it takes.
LONGEST = [
    (callbacks.DONE, ITEM, COUNT),
    (callbacks.DONE_PAID, ITEM, COUNT, COUNT, OTHER),
    (callbacks.DONE_FORGIVEN, ITEM, COUNT, COUNT, OTHER),
    (callbacks.UNDO_DONE, ITEM, OTHER),
    (callbacks.SNOOZE, ITEM, callbacks.SNOOZE_TOMORROW, COUNT),
    (callbacks.UNDO_SNOOZE, ITEM, COUNT),
    (callbacks.KEEP_OPEN, ITEM),
    (callbacks.UNDO_TICK, OTHER, ITEM, DAY),
    (callbacks.SHOW_SNOOZE_ALL,),
    (callbacks.SNOOZE_ALL, callbacks.SNOOZE_TOMORROW),
    (callbacks.MORE, ITEM),
    (callbacks.BACK,),
    (callbacks.DROP, ITEM),
    (callbacks.DROP_KEEPING_BALANCE, ITEM),
    (callbacks.DROP_FORGIVING, ITEM, COUNT),
    (callbacks.UNDO_DROP, ITEM),
    (callbacks.KEEP, ITEM, COUNT),
    (callbacks.SKIP, ITEM, DAY),
    (callbacks.SWAP_TURN, ITEM, DAY),
    (callbacks.TICK, OTHER, ITEM, COUNT, DAY),
    (callbacks.REMOVE_PART, OTHER),
    (callbacks.CHOOSE_PART, OTHER, ITEM),
    (callbacks.ASK_TITLE, ITEM),
    (callbacks.ASK_SNOOZE_DATE, ITEM, COUNT),
    (callbacks.ASK_SNOOZE_ALL_DATE,),
    (callbacks.ASK_NEW_DATE, ITEM, COUNT),
    (callbacks.ASK_PART, OTHER),
    (callbacks.REDRAW_REPLY, OTHER),
    (callbacks.PICK_ITEM, OTHER),
    (callbacks.PART_ABOVE, OTHER, ITEM, "r", COUNT),
    (callbacks.UNDO_NOTE, ITEM, OTHER, HASH),
    (callbacks.LIST, callbacks.PENDING_LIST, callbacks.BY_CATEGORY, ITEM, COUNT),
    (callbacks.VIEW, ITEM, callbacks.PENDING_LIST, callbacks.BY_CATEGORY, OTHER, COUNT),
    (callbacks.FILTERS, callbacks.BY_CATEGORY, COUNT),
    (callbacks.VIEW_ACT, ITEM, callbacks.UNDO_DONE, OTHER),
    (callbacks.VIEW_ACT, ITEM, callbacks.SNOOZE, callbacks.SNOOZE_TOMORROW, COUNT),
    (callbacks.VIEW_ACT, ITEM, callbacks.ASK_NEW_DATE, COUNT, DAY),
    (callbacks.VIEW_ACT, ITEM, callbacks.SET_MOMENT, "office"),
    (callbacks.VIEW_ACT, ITEM, callbacks.ASK_DATE, "start"),
    (callbacks.VIEW_ACT, ITEM, callbacks.SET_REPEAT, "15d", "done"),
    (callbacks.VIEW_ACT, ITEM, callbacks.SET_ENTRY, "o", OTHER),
    (callbacks.VIEW_ACT, ITEM, callbacks.PICK_MENU, "o", COUNT),
    (callbacks.VIEW_ACT, ITEM, callbacks.SET_WAIT, OTHER),
    (callbacks.VIEW_ACT, ITEM, callbacks.UNLINK, OTHER),
    (callbacks.VIEW_ACT, ITEM, callbacks.NEW_MONEY, "advance"),
    (callbacks.VIEW_ACT, ITEM, callbacks.SET_DIRECTION, "advance"),
    (callbacks.VIEW_ACT, ITEM, callbacks.SET_CURRENCY, "PEN"),
    (callbacks.VIEW_ACT, ITEM, callbacks.ASK_ENTRY, "adjustment_down"),
    (callbacks.VIEW_ACT, ITEM, callbacks.FIELD_MENU, "usual_amount"),
    (callbacks.VIEW_ACT, ITEM, callbacks.REVERSE, OTHER, COUNT),
    (callbacks.VIEW_ACT, ITEM, callbacks.DONE_PAID, COUNT, COUNT),
    (callbacks.VIEW_ACT, ITEM, callbacks.PAY_REST, "r", 10**16 - 1, COUNT),
    (callbacks.VIEW_ACT, ITEM, callbacks.PAY_RAISE, "r", 10**16 - 1, COUNT),
    (callbacks.PAY_USUAL, ITEM, COUNT, 10**16 - 1, "PEN"),
    (callbacks.OTHER_AMOUNT, ITEM, COUNT),
    (callbacks.NEW_HELD,),
    (callbacks.PICK_HELD, ITEM, OTHER),
    (callbacks.SETTINGS, callbacks.SET_SETTING, "snooze_short_minutes", "1"),
    (callbacks.SETTINGS, callbacks.RESET_SETTING, "snooze_short_minutes"),
    (callbacks.SETTINGS, callbacks.ASK_SETTING, "snooze_short_minutes"),
    (callbacks.SETTINGS, callbacks.SET_ZONE, 99, "Ciudad de México"),
    (callbacks.WEEK, callbacks.DROP_DAYS, "lunch", 127),
    (callbacks.WEEK, callbacks.SAVE_HOURS, "lunch", 127, "0930", "1800"),
    (callbacks.WEEK, callbacks.REMOVE_DAY, OTHER),
    (callbacks.TRIP, callbacks.REMOVE_TRIP, OTHER),
    (callbacks.TRIP, callbacks.PAUSE, OTHER, ITEM, DAY, 9999),
    (callbacks.BACKUP, callbacks.BACKUP_SET_FREQUENCY, "every_6h"),
    (callbacks.BACKUP, callbacks.BACKUP_SET_FREQUENCY, "never", 1),
    (callbacks.BACKUP, callbacks.BACKUP_SET_HOUR, 23),
    (callbacks.API_KEYS, callbacks.KEYS_REVOKE, ITEM),
]


def test_the_codes_are_the_ones_of_the_plan():
    codes = [
        "d",
        "dp",
        "df",
        "du",
        "s",
        "su",
        "n",
        "tu",
        "sa",
        "sA",
        "m",
        "b",
        "x",
        "xk",
        "xf",
        "xu",
        "k",
        "sk",
        "w",
        "t",
        "pr",
        "pc",
        "et",
        "ad",
        "aa",
        "ar",
        "ap",
        "pv",
        "pq",
        "pa",
        "un",
        "ls",
        "v",
        "lf",
        "va",
        "va",
        "va",
        "va",
        "va",
        "va",
        "va",
        "va",
        "va",
        "va",
        "va",
        "va",
        "va",
        "va",
        "va",
        "va",
        "va",
        "va",
        "va",
        "yv",
        "yw",
        "gn",
        "gp",
        "cf",
        "cf",
        "cf",
        "cf",
        "wk",
        "wk",
        "wk",
        "tp",
        "tp",
        "bk",
        "bk",
        "bk",
        "ak",
    ]
    assert [code for code, *_ in LONGEST] == codes


@pytest.mark.parametrize("code, parts", [(code, parts) for code, *parts in LONGEST])
def test_a_code_round_trips_within_64_bytes(code, parts):
    data = pack(code, *parts)
    assert len(data.encode()) <= 64
    unpacked_code, texts = unpack(data)
    assert unpacked_code == code
    readers = {uuid.UUID: to_id, int: to_int, str: str}
    assert [readers[type(part)](text) for part, text in zip(parts, texts, strict=True)] == parts


def test_a_uuid_is_22_url_safe_characters():
    assert pack("m", ITEM) == "m:_____________________w"


def test_64_bytes_pass_and_65_raise():
    assert pack("x", "a" * 62) == "x:" + "a" * 62
    with pytest.raises(ValueError):
        pack("x", "a" * 63)


def test_the_limit_counts_bytes():
    with pytest.raises(ValueError):
        pack("x", "ñ" * 32)


def test_a_part_with_a_colon_raises():
    with pytest.raises(ValueError):
        pack("pc", OTHER, "09:30")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "_" * 21,
        "_" * 23,
        "+" * 22,  # base64, but not URL-safe
        "=" * 22,
        "_" * 21 + "ñ",
        "_" * 22,  # sets bits a uuid does not have
    ],
)
def test_a_bad_id_raises_without_quoting_it(text):
    with pytest.raises(ValueError) as caught:
        to_id(text)
    assert str(caught.value) == "not an id"


@pytest.mark.parametrize("text", ["", "x", "-1", "+1", " 1", "1_000", "1.5", "²", "١"])
def test_a_non_number_raises_without_quoting_it(text):
    with pytest.raises(ValueError) as caught:
        to_int(text)
    assert str(caught.value) == "not a number"
