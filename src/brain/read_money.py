"""The amount a message says, its currency and who owes (spec section 5). The words are in rules/es.toml."""

import re
from dataclasses import dataclass, field
from decimal import Decimal

from brain import words

# The first amount the ledger cannot hold.
_TOO_MUCH = Decimal(10) ** 14
# The most characters read around an amount; looking no further keeps a long message quick.
_REACH = 60
# A Spanish infinitive, with the pronouns that may hang from it: «cobrar», «cobrarle», «dárselo».
_INFINITIVE = r"\w*(?:ar|er|ir)(?:me|te|se|le|les|lo|los|la|las|nos){0,2}"


@dataclass(frozen=True)
class Money:
    """An amount, where its words are, and the direction when a verb gives it."""

    amount: Decimal = field(repr=False)
    currency: str
    direction: str | None
    start: int
    end: int


class _Message:
    def __init__(self, text: str, names: list[str], money: dict, person: dict) -> None:
        self.text = text
        self.folded = words.fold(text)
        names = words.any_of(names) if names else r"(?!)"
        relative = rf"{words.any_of(person['possessive'])} {words.any_of(person['relatives'])}"
        self.people = rf"(?:{names}|{relative})"
        self.money = money

    def person_at(self, start):
        """Whether a person is named there: a known name, «mi» and a relative, or a capitalised word."""
        known = re.compile(rf"{self.people}(?!\w)").match(self.folded, start)
        return bool(known) or self.text[start : start + 1].isupper()

    def person_follows(self, end, preposition):
        match = re.compile(rf"\s+(?:{preposition}) (?=\w)").match(self.folded, end)
        return bool(match) and self.person_at(match.end())

    def verb_ends(self, phrases, start):
        """Whether one of the verbs is just before, with «a» and a person at most between."""
        verb = rf"(?<!\w){words.any_of(phrases)}(?: a (?P<person>{self.people}|\w+))? $"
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

        helping = words.any_of(self.money["helping"])
        helped = rf"(?<!\w){helping}(?= (?:que )?{_INFINITIVE}(?!\w))"
        no_way = {match.start() for match in re.finditer(helped, self.folded)}

        verbs = []
        for way, group in phrases.items():
            guard = other_word if way == "advance" else ""
            for match in re.finditer(rf"(?<!\w){guard}{words.any_of(group)}(?!\w)", self.folded):
                if match.start() not in no_way:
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
    message = _Message(text, names, money, spanish["person"])
    if re.search(rf"(?<!\w){words.any_of(money['no_money'] + money['settled'])}(?!\w)", message.folded):
        return None

    for match in re.finditer(words.amount_pattern(spanish), message.folded):
        value, said = words.amount_of(match, spanish)
        start, end = match.span()
        if not said and not message.is_amount(start, end):
            continue
        if 0 < value < _TOO_MUCH:
            return Money(value, said or default_currency, message.direction(start, end, bool(said)), start, end)
    return None
