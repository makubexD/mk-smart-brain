"""Messages about what exists (spec section 6): a question or a payment. The words are in rules/es.toml.

Only a whole message is one: inside a longer line the same words are part of an item.
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal

from brain import words

# Up to three words with no digit: «Rosa», «Juan Pérez».
_NAME = r"(?P<name>[^\W\d_]+(?: [^\W\d_]+){0,2})"


@dataclass(frozen=True)
class Question:
    """What is owed which way, with one person or in all."""

    direction: str
    name: str | None = field(repr=False, default=None)


@dataclass(frozen=True)
class Payment:
    """Money that was paid or given back. `currency` is None when none was said."""

    direction: str
    name: str = field(repr=False)
    amount: Decimal = field(repr=False)
    currency: str | None


def _whole(template, folded, spanish):
    """The match of the whole message with a phrase of the words file, or None."""
    possessive = words.any_of(spanish["person"]["possessive"])
    slots = {"{amount}": words.amount_pattern(spanish), "{name}": rf"(?:{possessive} )?{_NAME}"}
    pieces = re.split(r"(\{amount\}|\{name\})", words.fold(template))
    body = "".join(slots.get(piece) or re.escape(piece) for piece in pieces)
    return re.fullmatch(rf"[\s¿¡]*{body}[\s?!.]*", folded)


def read(message):
    """The question or payment the message is, or None. `message` is NFC text."""
    spanish = words.load()
    folded = words.fold(words.mask(message))
    for direction, templates in spanish["about"]["questions"].items():
        for template in templates:
            if match := _whole(template, folded, spanish):
                name = message[slice(*match.span("name"))] if "{name}" in template else None
                return Question(direction, name)
    for direction, templates in spanish["about"]["payments"].items():
        for template in templates:
            if match := _whole(template, folded, spanish):
                amount, currency = words.amount_of(match, spanish)
                if amount:
                    return Payment(direction, message[slice(*match.span("name"))], amount, currency)
    return None
