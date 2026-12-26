"""The words and buttons of «Copia de seguridad». Pure: every value is read already."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from brain import backup_schedule, callbacks, screen_text
from brain.account_link import Account
from brain.layout import Keyboard, day_text
from brain.screen_text import button
from brain.texts import texts

_HOURS_PER_ROW = 4
_FREQUENCIES_PER_ROW = 2
# Decimal units, as phones count them.
_UNIT_STEP = 1000
_UNITS = ("kb", "mb", "gb")

_KEYS = {
    "title": (),
    "last": ("when",),
    "sized": ("when", "size"),
    "none": (),
    "today": ("time",),
    "yesterday": ("time",),
    "day": ("day", "time"),
    "failed": (),
    "account_none": (),
    "account_hand": (),
    "account_linked": (),
    "account_email": ("email",),
    "frequency": ("name",),
    "frequency_at": ("name", "time"),
    **dict.fromkeys(backup_schedule.FREQUENCIES, ()),
    "bytes": ("number",),
    **dict.fromkeys(_UNITS, ("number",)),
    "now": (),
    "frequency_button": (),
    "hour_button": (),
    "account_button": (),
    "ask_frequency": (),
    "ask_hour": (),
    "ask_never": (),
    "yes_never": (),
    "asking": (),
    "link_first": (),
    "done": ("size",),
    "done_unsized": (),
    "copy_failed": (),
    "sign_in": ("url", "code"),
    "linked": (),
    "linked_email": ("email",),
    "unlinked": (),
    "no_drive": (),
    "other_remote": (),
    "no_google": (),
    "no_client": (),
    "bad_client": (),
}
for _name, _placeholders in _KEYS.items():
    texts.declare(f"backup.{_name}", *_placeholders)


def say(name: str, /, **values: object) -> str:
    return texts.render(f"backup.{name}", **values)


def screen(
    ok_at: datetime | None,
    size: int | None,
    failed: bool,
    account: Account | None,
    frequency: str,
    at: time,
    now: datetime,
    zone: ZoneInfo,
) -> tuple[str, Keyboard]:
    """The last copy, the account and the schedule. `size` is of the copy made at `ok_at`."""
    lines = [say("title"), _last_line(ok_at, size, now, zone)]
    if failed:
        lines.append(say("failed"))
    lines.append(_account_line(account))
    lines.append(_frequency_line(frequency, at))
    keyboard = [
        [_button(say("now"), callbacks.BACKUP_NOW)],
        [
            _button(say("frequency_button"), callbacks.BACKUP_FREQUENCIES),
            _button(say("hour_button"), callbacks.BACKUP_HOURS),
        ],
        [_button(say("account_button"), callbacks.BACKUP_ACCOUNT)],
        [button(screen_text.say("back"), callbacks.SETTINGS, callbacks.SETTINGS_LIST)],
    ]
    return "\n".join(lines), keyboard


def entry_button() -> dict[str, str]:
    """The way in, under `/ajustes`."""
    return _button(say("title"), callbacks.BACKUP_SHOW)


def frequencies() -> tuple[str, Keyboard]:
    choices = [
        _button(say(name).capitalize(), callbacks.BACKUP_SET_FREQUENCY, name) for name in backup_schedule.FREQUENCIES
    ]
    keyboard = _in_rows(choices, _FREQUENCIES_PER_ROW)
    keyboard.append([_back(callbacks.BACKUP_SHOW)])
    return say("ask_frequency"), keyboard


def hours() -> tuple[str, Keyboard]:
    choices = [_button(f"{hour:02d}", callbacks.BACKUP_SET_HOUR, hour) for hour in range(24)]
    keyboard = _in_rows(choices, _HOURS_PER_ROW)
    keyboard.append([_back(callbacks.BACKUP_SHOW)])
    return say("ask_hour"), keyboard


def confirm_never() -> tuple[str, Keyboard]:
    yes = _button(say("yes_never"), callbacks.BACKUP_SET_FREQUENCY, "never", 1)
    return say("ask_never"), [[yes, _back(callbacks.BACKUP_FREQUENCIES)]]


def done_text(size: int | None) -> str:
    return say("done_unsized") if size is None else say("done", size=size_text(size))


def size_text(size: int) -> str:
    """As «2,4 MB»: one decimal, and none when it is a zero."""
    if size < _UNIT_STEP:
        return say("bytes", number=size)
    value = size / _UNIT_STEP
    place = 0
    # Rounded first, so that 999 999 bytes read as 1 MB and not as 1000 KB.
    while round(value, 1) >= _UNIT_STEP and place < len(_UNITS) - 1:
        value /= _UNIT_STEP
        place += 1
    number = f"{value:.1f}".removesuffix(".0").replace(".", ",")
    return say(_UNITS[place], number=number)


def _last_line(ok_at: datetime | None, size: int | None, now: datetime, zone: ZoneInfo) -> str:
    if ok_at is None:
        return say("none")
    when = _when(ok_at.astimezone(zone), now.astimezone(zone))
    if size is not None:
        when = say("sized", when=when, size=size_text(size))
    return say("last", when=when)


def _when(made: datetime, now: datetime) -> str:
    at = f"{made:%H:%M}"
    if made.date() == now.date():
        return say("today", time=at)
    if made.date() == now.date() - timedelta(days=1):
        return say("yesterday", time=at)
    return say("day", day=day_text(made.date(), now.year), time=at)


def _account_line(account: Account | None) -> str:
    if account is None:
        return say("account_none")
    if account.by_hand:
        return say("account_hand")
    if account.email is None:
        return say("account_linked")
    return say("account_email", email=account.email)


def _frequency_line(frequency: str, at: time) -> str:
    if frequency == "never":
        return say("frequency", name=say(frequency))
    return say("frequency_at", name=say(frequency), time=f"{at:%H:%M}")


def _button(text: str, action: str, *values: int | str) -> dict[str, str]:
    return button(text, callbacks.BACKUP, action, *values)


def _back(action: str) -> dict[str, str]:
    return _button(screen_text.say("back"), action)


def _in_rows(buttons: list[dict[str, str]], size: int) -> Keyboard:
    return [buttons[start : start + size] for start in range(0, len(buttons), size)]
