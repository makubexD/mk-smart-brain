"""Links that open a chat with a person, the text filled in (spec-delivery.md section 5). The user presses send."""

import re
from urllib.parse import quote

from brain.channel import Link
from brain.texts import texts

# By the person's role in the item. «for» has no title: it is a greeting.
_PLACEHOLDERS = {"counterparty": ("title",), "from": ("title",), "for": (), "with": ("title",)}
for _role, _names in _PLACEHOLDERS.items():
    texts.declare(f"contact_links.{_role}", *_names)

_SEPARATORS = str.maketrans("", "", " .-()[]")


def links(
    role: str, title: str, phone: str | None, username: str | None, country_code: str, private: bool
) -> tuple[Link, ...]:
    """A link for each way to reach the person; with none, one that asks which contact. A private item has no text."""
    values = {name: title for name in _PLACEHOLDERS[role]}
    text = "" if private else quote(texts.render(f"contact_links.{role}", **values), safe="")
    found = []
    number = _number(phone, country_code)
    if number:
        found.append(Link("whatsapp", f"https://wa.me/{number}?text={text}"))
    name = (username or "").removeprefix("@")
    if re.fullmatch(r"[A-Za-z0-9_]{5,32}", name):
        found.append(Link("telegram", f"https://t.me/{name}?text={text}"))
    return tuple(found) or (Link("whatsapp", f"https://wa.me/?text={text}"),)


def _number(phone: str | None, country_code: str) -> str | None:
    """The full international number, digits only, or None."""
    digits = (phone or "").translate(_SEPARATORS)
    if digits.startswith("+"):
        digits = digits[1:]
    elif digits.startswith("00"):
        digits = digits[2:]
    elif not (digits.startswith(country_code) and len(digits) > 9):
        digits = country_code + digits if digits else ""
    return digits if re.fullmatch(r"[0-9]{8,15}", digits) else None
