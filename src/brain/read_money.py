"""The amount a message says, its currency and who owes (spec section 5). The words are in rules/es.toml."""

import re
from dataclasses import dataclass, field
from decimal import Decimal

from brain import words

# The first amount the ledger cannot hold.
_TOO_MUCH = Decimal(10) ** 14
# The most characters read around an amount; looking no further keeps a long message quick.
_REACH = 60
# 1,400 and 1.400,50: three digits after a mark are thousands, one or two are decimals.
_NUMBER = r"(?:\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)"


@dataclass(frozen=True)
class Money:
    """An amount, where its words are, and the direction when a verb gives it."""

    amount: Decimal = field(repr=False)
    currency: str
    direction: str | None
    start: int
    end: int


def _number(said):
    whole, decimals = re.fullmatch(r"(.*?)(?:[.,](\d{1,2}))?", said).groups()
    whole = re.sub(r"[.,]", "", whole)
    return Decimal(f"{whole}.{decimals}" if decimals else whole)


def _amount(match):
    if match["number"]:
        return _number(match["number"])
    return _number(match["thousands"] or "1") * 1000 + int(match["rest"] or 0)


class _Message:
    def __init__(self, text, names, money):
        self.text = text
        self.folded = words.fold(text)
        self.names = words.any_of(names) if names else r"(?!)"
        self.money = money

    def person_at(self, start):
        """Whether a person is named there: a known name, or a capitalised word."""
        known = re.compile(rf"{self.names}(?!\w)").match(self.folded, start)
        return bool(known) or self.text[start : start + 1].isupper()

    def person_follows(self, end, preposition):
        match = re.compile(rf"\s+(?:{preposition}) (?=\w)").match(self.folded, end)
        return bool(match) and self.person_at(match.end())

    def verb_ends(self, phrases, start):
        """Whether one of the verbs is just before, with «a» and a person at most between."""
        verb = rf"(?<!\w){words.any_of(phrases)}(?: a (?P<person>\w+))? $"
        match = re.compile(verb).search(self.folded, max(0, start - _REACH), start)
        return bool(match) and (match["person"] is None or self.person_at(match.start("person")))

    def is_amount(self, start, end):
        """Whether a number with no currency is money, and not a count of something."""
        if self.verb_ends(self.money["held"], start):
            return self.person_follows(end, "de")
        if not self.verb_ends(self.money["bare"], start):
            return False
        after = rf"\s*(?:$|[.,;!?)\n])|\s+{words.any_of(self.money['before_date'])}(?!\w)"
        return bool(re.compile(after).match(self.folded, end)) or self.person_follows(end, "a|de")

    def direction(self, start, end, said_currency):
        """Of the verb nearest before the amount, else the first after it."""
        phrases = {way: self.money[way] for way in ("owe", "owed", "held", "advance")}
        if said_currency:
            phrases["owe"] = phrases["owe"] + self.money["owe_with_currency"]
        if self.person_follows(end, "de"):
            phrases["held"] = phrases["held"] + self.money["held_of"]
        other_word = "".join(rf"(?<!{words.fold(word)} )" for word in self.money["not_advance"])

        verbs = []
        for way, group in phrases.items():
            guard = other_word if way == "advance" else ""
            for match in re.finditer(rf"(?<!\w){guard}{words.any_of(group)}(?!\w)", self.folded):
                verbs.append((match.start(), way))
        verbs.sort()
        before = [way for position, way in verbs if position < start]
        if before:
            return before[-1]
        return verbs[0][1] if verbs else None


def read(text, default_currency, names):
    """The first amount of money in the text, or nothing. `names` are those of the known people."""
    spanish = words.load()
    money = spanish["money"]
    message = _Message(text, names, money)
    if re.search(rf"(?<!\w){words.any_of(money['no_money'])}(?!\w)", message.folded):
        return None

    currencies = {words.fold(said): code for code, group in spanish["currencies"].items() for said in group}
    symbols = {words.fold(said): code for code, group in money["symbols"].items() for said in group}
    amount = (
        rf"(?<![\w.,:/$])(?:(?P<symbol>{words.any_of(symbols)}) ?)?"
        rf"(?:(?:(?P<thousands>{_NUMBER}) )?mil(?: (?P<rest>\d{{1,3}})(?!\d))?|(?P<number>{_NUMBER}))"
        rf"(?: ?(?P<currency>{words.any_of(currencies)}))?(?!\w)(?![.,:/]\d)"
    )
    for match in re.finditer(amount, message.folded):
        said = currencies.get(match["currency"]) or symbols.get(match["symbol"])
        start, end = match.span()
        if not said and not message.is_amount(start, end):
            continue
        value = _amount(match)
        if 0 < value < _TOO_MUCH:
            return Money(value, said or default_currency, message.direction(start, end, bool(said)), start, end)
    return None
