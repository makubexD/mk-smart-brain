"""The settings the user is shown, by `/ajustes` and by the API, in their order.

It imports what declares each of them, and what moves the reminders when one changes, so that whoever imports this has
them all.
"""

from brain import calendar_store, follow_up_store, ledger, messages, settings  # noqa: F401  they declare

# The setting with the rows of a page, of a list or of a history.
PAGE_SIZE_KEY = "list_page_size"
_DEFAULT_PAGE_SIZE = 8
# More rows than this leave too little of each title in one message.
_MAX_PAGE_SIZE = 20

settings.registry.declare(
    settings.Setting(PAGE_SIZE_KEY, "int", _DEFAULT_PAGE_SIZE, "telegram", lambda size: 1 <= size <= _MAX_PAGE_SIZE)
)

# The setting with the most characters of a title in a row of a list.
LIST_TITLE_CHARS_KEY = "list_title_chars"
_DEFAULT_LIST_TITLE_CHARS = 40
_MIN_LIST_TITLE_CHARS, _MAX_LIST_TITLE_CHARS = 10, 100

settings.registry.declare(
    settings.Setting(
        LIST_TITLE_CHARS_KEY,
        "int",
        _DEFAULT_LIST_TITLE_CHARS,
        "telegram",
        lambda chars: _MIN_LIST_TITLE_CHARS <= chars <= _MAX_LIST_TITLE_CHARS,
    )
)

# In the order `/ajustes` lists them; each needs a `screen.setting_<key>` name.
SETTING_KEYS = (
    PAGE_SIZE_KEY, "default_currency", "due_lead_days", "undated_every_days", "ask_after_days", "ask_again_days",
    "escalate_after_days", "escalate_every_hours", "snooze_short_minutes", "snooze_limit", "morning_check",
    "lunch_is_personal", "urgent_at_lunch", "late_after_minutes", "group_max_items", "line_max_chars",
    "default_country_code", "quiet_after_save_minutes", LIST_TITLE_CHARS_KEY,
)  # fmt: skip
