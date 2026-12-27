"""A button's `callback_data` to an action and back. Pure.

The data is the action's code and its parts, joined by `:`. Telegram takes at most 64 bytes of it.
"""

import base64
import uuid
from decimal import Decimal

# The parts of each code follow it.
DONE = "d"  # item count
DONE_PAID = "dp"  # item count revision [outbox], with the outbox for a morning-check tick
DONE_FORGIVEN = "df"  # item count revision [outbox]
UNDO_DONE = "du"  # item completion
SNOOZE = "s"  # item choice revision
UNDO_SNOOZE = "su"  # item revision
KEEP_OPEN = "n"  # item
UNDO_TICK = "tu"  # outbox item day
SHOW_SNOOZE_ALL = "sa"
SNOOZE_ALL = "sA"  # choice
MORE = "m"  # item
BACK = "b"
DROP = "x"  # item
DROP_KEEPING_BALANCE = "xk"  # item
DROP_FORGIVING = "xf"  # item revision
UNDO_DROP = "xu"  # item
KEEP = "k"  # item revision
SKIP = "sk"  # item day
SWAP_TURN = "w"  # item day
TICK = "t"  # outbox item count day
REMOVE_PART = "pr"  # part
CHOOSE_PART = "pc"  # part choice
ASK_TITLE = "et"  # item
ASK_SNOOZE_DATE = "ad"  # item revision
ASK_SNOOZE_ALL_DATE = "aa"
ASK_NEW_DATE = "ar"  # item revision
ASK_PART = "ap"  # part
REDRAW_REPLY = "pv"  # part
# A choice for a payment above the balance, under its reply.
PART_ABOVE = "pa"  # part item choice revision
PICK_ITEM = "pq"  # outbox, the row of the item's line in the reminder replied to
UNDO_NOTE = "un"  # item handled-row hash, the hash being the CRC-32 of the added line
# The screens. No filter is two empty parts.
LIST = "ls"  # list filter-kind filter-id page
VIEW = "v"  # item list filter-kind filter-id page
FILTERS = "lf"  # filter-kind page
# Every button of an item's view and its menus: an action a reminder has too is named by its code.
VIEW_ACT = "va"  # item action [value] [value]
# The actions only a view has: a menu in place of its buttons.
SNOOZE_MENU = "ms"
EDIT_MENU = "me"
ASK_NOTE = "an"
REMOVE_NOTE = "nr"
SET_URGENT = "eu"  # 1 or 0
SET_PRIVATE = "ep"  # 1 or 0
MOMENT_MENU = "mm"
SET_MOMENT = "mo"  # moment
TRIP_MENU = "tm"
SET_TRIP = "tr"  # 1 to pause, 0 to go on
# The pickers of a category, a project and a person. A field is one letter, as `view_edit_text.FIELDS` names them.
PEOPLE_MENU = "pm"
PICK_MENU = "lm"  # field page
SET_ENTRY = "se"  # field entry
SET_NAMED = "sn"  # field entry, an archived one is restored
REMOVE_ENTRY = "re"  # field entry
ASK_NAME = "nn"  # field
DATE_MENU = "md"
DATE_ROLE = "dr"  # role
ASK_DATE = "da"  # role
REMOVE_DATE = "dx"  # role
REMIND_MENU = "mr"
PACE_MENU = "mp"
SET_PACE = "sp"  # a preset such as 2h, empty for the default
REPEAT_MENU = "mq"
REPEAT_FROM_MENU = "mf"  # date or done
SET_REPEAT = "sr"  # a preset such as 1w and date or done, both empty to end it
IGNORE_MENU = "mi"
SET_IGNORE = "si"  # ask, never or escalate
TURNS_MENU = "mt"
SET_TURN = "st"  # days, empty to end them
WAIT_MENU = "mw"  # page
SET_WAIT = "sw"  # item, empty to stop waiting
LINK_MENU = "mk"  # page
LINK = "ka"  # item
UNLINK = "kr"  # item
# The money record. A field button carries the value it sets, so a double tap has one effect.
MONEY_MENU = "ym"
NEW_MONEY = "yn"  # direction, only for an item with no record
CURRENCY_MENU = "yc"
SET_CURRENCY = "ys"  # currency code
DIRECTION_MENU = "yd"
SET_DIRECTION = "yt"  # direction
REMOVE_MONEY = "yx"
ASK_ENTRY = "ya"  # entry type, its amount is asked in words
# The amounts a record holds beside its entries: the total of an advance and what a bill usually costs.
FIELDS = ("agreed_total", "usual_amount")
FIELD_MENU = "yf"  # field, to change or remove one that is set
ASK_FIELD = "yq"  # field, its amount is asked in words
REMOVE_FIELD = "yo"  # field
HISTORY = "yh"  # page, the entries in place of the view
REVERSE = "yz"  # entry page
# The buttons of «¿Cuánto fue?» on a bill with a usual amount. `count` is all its completions.
PAY_USUAL = "yv"  # item count cents currency
OTHER_AMOUNT = "yw"  # item count, the amount is asked in words
# What an offer for an amount above the balance records. Both carry the amount typed, so it can be offered again.
PAY_REST = "yr"  # entry type letter, cents, revision
PAY_RAISE = "yu"  # entry type letter, cents, revision

# «Nuevo…» of the held money, which has no item yet, and the pick among several people of the typed name.
NEW_HELD = "gn"
PICK_HELD = "gp"  # prompt person

# `/ajustes`: the code, then one of these actions and its values. A setting goes by its key.
SETTINGS = "cf"
SETTINGS_LIST = "l"
OPEN_SETTING = "o"  # key
OPEN_ZONE = "z"
SET_SETTING = "s"  # key 1|0
RESET_SETTING = "r"  # key
ASK_SETTING = "a"  # key, its value is typed
SET_ZONE = "c"  # place city, the place among the zones of the city table
ASK_ZONE = "t"

# `/horario`: the code, then one of these actions and its values. A kind is sleep, work or lunch. Days are seven bits,
# Monday the lowest, and a button carries the days chosen after its tap.
WEEK = "wk"
SHOW_WEEK = "s"
WEEK_KIND = "k"  # kind
PICK_DAYS = "p"  # kind days
DROP_DAYS = "x"  # kind days
ASK_HOURS = "h"  # kind days
SAVE_HOURS = "w"  # kind days start end, a time as 0930
DAYS_OFF = "d"
OFF_DAY = "o"  # day, as its ordinal
ASK_DAYS = "a"  # off or work
REMOVE_DAY = "r"  # change
TRIP = "tp"
TRIP_LIST = "l"
SHOW_TRIP = "s"  # trip
NEW_TRIP = "n"
CHANGE_TRIP = "c"  # trip
REMOVE_TRIP = "x"  # trip
REVIEW = "v"  # trip page
SET_HOME = "h"  # trip item 1|0 page, 1 to pause on trips
PAUSE = "y"  # trip item day page, the day being the due's ordinal

# «Copia de seguridad», of the owner only: the code, then one of these actions and its value.
BACKUP = "bk"
BACKUP_SHOW = "s"
BACKUP_FREQUENCIES = "f"
BACKUP_SET_FREQUENCY = "q"  # frequency, and 1 once «never» is confirmed
BACKUP_HOURS = "h"
BACKUP_SET_HOUR = "t"  # hour, 0 to 23
BACKUP_NOW = "n"
BACKUP_ACCOUNT = "a"

# «Llaves de la API», of the owner only: the code, then one of these actions and its value.
API_KEYS = "ak"
KEYS_SHOW = "s"
KEYS_ASK_REVOKE = "x"  # key
KEYS_REVOKE = "y"  # key

# The lists of a screen.
TODAY_LIST = "t"
PENDING_LIST = "p"
DONE_LIST = "d"
HELD_LIST = "g"

# What a list is filtered by.
BY_CATEGORY = "c"
BY_PROJECT = "j"
BY_PERSON = "p"

# The choices of a snooze.
SNOOZE_HOUR = "h"
SNOOZE_LATER = "l"
SNOOZE_TOMORROW = "t"

MAX_DATA_BYTES = 64
_SEPARATOR = ":"
_ID_CHARS = 22  # 16 bytes in base64, without the padding


def pack(code: str, *parts: uuid.UUID | int | str) -> str:
    texts = [_text(part) for part in parts]
    if any(_SEPARATOR in text for text in texts):
        raise ValueError("a part holds the separator")
    data = _SEPARATOR.join([code, *texts])
    if len(data.encode()) > MAX_DATA_BYTES:
        raise ValueError("callback data is too long")
    return data


def unpack(data: str) -> tuple[str, list[str]]:
    code, *parts = data.split(_SEPARATOR)
    return code, parts


def to_id(text: str) -> uuid.UUID:
    if len(text) == _ID_CHARS and text.isascii():
        try:
            value = uuid.UUID(bytes=base64.urlsafe_b64decode(text + "=="))
        except ValueError:
            pass
        else:
            # The decoder skips foreign characters and spare bits, so only the exact form counts.
            if _text(value) == text:
                return value
    raise ValueError("not an id")


def to_int(text: str) -> int:
    if text.isascii() and text.isdigit():
        return int(text)
    raise ValueError("not a number")


def to_cents(text: str) -> Decimal:
    """An amount of money as a button has it, in whole cents."""
    # An amount is below 10^14, so its cents are 16 digits at most.
    if len(text) > 16:
        raise ValueError("too many digits")
    return Decimal(to_int(text)) / 100


def _text(part: uuid.UUID | int | str) -> str:
    if isinstance(part, uuid.UUID):
        return base64.urlsafe_b64encode(part.bytes).decode().rstrip("=")
    return str(part)
