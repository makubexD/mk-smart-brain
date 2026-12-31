"""The words the capture rules look for, in rules/es.toml, and how a message is prepared to be read."""

import re
import tomllib
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

ES = Path(__file__).parent / "rules" / "es.toml"

# «», "" and “” quotes, then web addresses. An unclosed quote matches nothing.
_HIDDEN = re.compile(r'«[^«»]*»|"[^"]*"|“[^“”]*”|(?i:\b(?:https?://|www\.))\S+')

# «1 200» and «1'200». Not after an article: in «el 15 200 soles» the 15 is a day.
_SPACED = r"(?<!\bel )(?<!\bdel )(?<!\bal )(?<!\blas )\d{1,3}(?:[ '’]\d{3})+(?!\d)(?:[.,]\d{1,2})?"
# 1,400 and 1.400,50: three digits after a mark are thousands, one or two are decimals.
_NUMBER = rf"(?:{_SPACED}|\d{{1,3}}(?:[.,]\d{{3}})+(?:[.,]\d{{1,2}})?|\d+(?:[.,]\d{{1,2}})?)"
# «2 soles 50» and «2 soles con 50»: cents said apart. They are not read, rather than read as 2.
_CENTS_APART = r"(?! (?:con )?\d{2}(?![\w.,:/%-]| (?:de|dias|semanas|meses|am|pm)(?!\w)))"
# With no ending: «parte» and «Carlos» would read as one.
BARE_INFINITIVE = r"\w*(?:ar|er|ir)"
INFINITIVE = rf"{BARE_INFINITIVE}(?:me|te|se|le|les|lo|la|los|las)?(?!\w)"


@dataclass(frozen=True)
class Found:
    """One thing read: its kind, its value, and where its words are.

    A span with nothing in it leaves the words in the title. `on` is the first day «cada lunes» means. A turn has
    its second phrase in `also` and the other person's name in `name`.
    """

    kind: str
    value: object = field(repr=False)
    start: int
    end: int
    on: date | None = None
    also: tuple[tuple[int, int], ...] = ()
    name: tuple[int, int] | None = None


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


def remind_verbs(spanish):
    """A pattern for a verb that asks to be reminded, with its ending if it has one."""
    lists = spanish["title"]
    return rf"{any_of(lists['remind'])}(?:{any_of(lists['remind_endings'])})?"


def folded_keys(table):
    """The table with its words folded like the text."""
    return {fold(word): value for word, value in table.items()}


def called(names: list[str]) -> list[str]:
    """The names with, for one that is a relative's word, their other words: «mamá» is «madre» too."""
    kin = folded_keys(load()["person"]["kin"])
    others = [word for name in names for word in kin.get(fold(name), {}).get("also", [])]
    return list(dict.fromkeys([*names, *others]))


def mask(text):
    """The text with quotes and web addresses as spaces, so they are never read. The length is kept."""
    return _HIDDEN.sub(lambda match: " " * len(match[0]), text)


def amount_pattern(spanish):
    """A pattern for an amount in folded text: «200», «s/ 200», «1,400 soles», «2 mil 500»."""
    currencies = [said for group in spanish["currencies"].values() for said in group]
    symbols = [said for group in spanish["money"]["symbols"].values() for said in group]
    return (
        rf"(?<![\w.,:/$])(?:(?P<symbol>{any_of(symbols)}) ?)?"
        rf"(?:(?:(?P<thousands>{_NUMBER}) )?mil(?: (?P<rest>\d{{1,3}})(?!\d))?|(?P<number>{_NUMBER}))"
        rf"(?: ?(?P<currency>{any_of(currencies)}){_CENTS_APART})?(?!\w)(?![.,:/]\d)"
    )


def _number(said):
    whole, decimals = re.fullmatch(r"(.*?)(?:[.,](\d{1,2}))?", said).groups()
    whole = re.sub(r"[.,'’ ]", "", whole)
    return Decimal(f"{whole}.{decimals}" if decimals else whole)


def amount_of(match, spanish):
    """The number an `amount_pattern` match says, and the currency it says or None."""
    if match["number"]:
        value = _number(match["number"])
    else:
        value = _number(match["thousands"] or "1") * 1000 + int(match["rest"] or 0)
    said = None
    for groups, word in ((spanish["currencies"], match["currency"]), (spanish["money"]["symbols"], match["symbol"])):
        codes = {fold(each): code for code, group in groups.items() for each in group}
        said = said or codes.get(word)
    return value, said
