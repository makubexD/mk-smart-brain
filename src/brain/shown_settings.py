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

# In the order `/ajustes` lists them; each needs a `screen.setting_<key>` name.
SETTING_KEYS = (
    PAGE_SIZE_KEY, "default_currency", "due_lead_days", "undated_every_days", "ask_after_days", "ask_again_days",
    "escalate_after_days", "escalate_every_hours", "snooze_short_minutes", "snooze_limit", "morning_check",
    "lunch_is_personal", "urgent_at_lunch", "late_after_minutes", "group_max_items", "line_max_chars",
    "default_country_code",
)  # fmt: skip
