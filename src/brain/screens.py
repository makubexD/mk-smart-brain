"""What each command and screen button shows (spec-telegram.md section 5)."""

from brain import settings

PAGE_SIZE_KEY = "list_page_size"
_DEFAULT_PAGE_SIZE = 8
# More rows than this leave too little of each title in one message.
_MAX_PAGE_SIZE = 20

settings.registry.declare(
    settings.Setting(
        PAGE_SIZE_KEY, "int", _DEFAULT_PAGE_SIZE, "telegram", lambda size: 1 <= size <= _MAX_PAGE_SIZE
    )
)
