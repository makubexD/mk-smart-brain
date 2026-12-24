"""The words the capture rules look for, in rules/es.toml, and how a message is prepared to be read."""

import re
import tomllib
import unicodedata
from pathlib import Path

ES = Path(__file__).parent / "rules" / "es.toml"

# «», "" and “” quotes, then web addresses. An unclosed quote matches nothing.
_HIDDEN = re.compile(r'«[^«»]*»|"[^"]*"|“[^“”]*”|(?i:\b(?:https?://|www\.))\S+')


def load():
    # Read every time, so an edited word applies at once.
    return tomllib.loads(ES.read_text(encoding="utf-8"))


def _fold_character(character):
    lower = character.lower()[0]  # «İ» lowers to two characters
    if lower == "ñ":
        return lower
    base, *marks = unicodedata.normalize("NFD", lower)
    if marks and all(map(unicodedata.combining, marks)):
        return base
    return lower


def fold(text):
    """Lower case without accents, keeping «ñ». As long as the NFC text, so a span found here points into it."""
    return "".join(map(_fold_character, unicodedata.normalize("NFC", text)))


def any_of(phrases):
    """A pattern for one of the phrases, folded like the text, the longest first."""
    folded = sorted(map(fold, phrases), key=len, reverse=True)
    return "(?:" + "|".join(map(re.escape, folded)) + ")"


def folded_keys(table):
    """The table with its words folded like the text."""
    return {fold(word): value for word, value in table.items()}


def mask(text):
    """The text with quotes and web addresses as spaces, so they are never read. The length is kept."""
    return _HIDDEN.sub(lambda match: " " * len(match[0]), text)
