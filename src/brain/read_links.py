"""The people, project, category and lock a message names (spec section 5). The words are in rules/es.toml."""

import re

from brain import words
from brain.words import Found

# The most characters role words take before a name; looking no further keeps a long message quick.
_REACH = 60
# A capitalised word, or two: «Carla», «Carla Paz».
_NAME = r"\w+(?: \w+)?"


def _spellings(people):
    """{folded name: ids of the people who go by it}."""
    found = {}
    for person_id, names in people:
        for name in names:
            found.setdefault(" ".join(words.fold(name).split()), []).append(person_id)
    return found


def _named(folded, names):
    """The matches of the known names as whole words, the longest first where two start together."""
    if not names:
        return []
    pattern = "|".join(r"\s+".join(map(re.escape, name.split())) for name in sorted(names, key=len, reverse=True))
    return list(re.finditer(rf"(?<!\w)(?:{pattern})(?!\w)", folded))


def mask_names(text, people):
    """The text with the known names as spaces, so a name is no date. A month or weekday stays where it is one."""
    spanish = words.load()
    date_words = spanish["date"]
    folded = words.fold(text)
    months = set(words.folded_keys(date_words["months"]))
    weekdays = set(map(words.fold, date_words["weekdays"]))
    ranges = [word for part in spanish["ranges"].values() for word in part["words"]]
    repeat = spanish["repeat"]
    # What makes a month or a weekday a date: «15 de julio», «fines de julio», «en julio», «el domingo».
    before_month = rf"(?:\d de|{words.any_of(ranges)}|{words.any_of(date_words['in'])}) $"
    before_weekday = rf"(?<!\w){words.any_of(date_words['articles'] + repeat['every'] + repeat['weekly'])} $"

    for match in _named(folded, _spellings(people)):
        before = before_month if match[0] in months else before_weekday if match[0] in weekdays else None
        if before and re.compile(before).search(folded, max(0, match.start() - _REACH), match.start()):
            continue
        text = text[: match.start()] + " " * len(match[0]) + text[match.end() :]
    return text


def _runs_on(text, end, date_words, spellings):
    """Whether a further capitalised word makes the name another one: «Ana María» is not Ana."""
    match = re.compile(r" (\w+)").match(text, end)
    if not match or not (len(match[1]) > 1 and match[1].istitle()):
        return False
    word = words.fold(match[1])
    listed = [*date_words["weekdays"], *date_words["months"], *date_words["relative"], *date_words["articles"]]
    return word not in {words.fold(each) for each in listed} and word not in spellings


class _Roles:
    def __init__(self, text, folded, spanish, has_money):
        self.text = text
        self.folded = folded
        self.has_money = has_money
        person = spanish["person"]
        possessive = rf"(?:{words.any_of(person['possessive'])} )?"
        self.before = {
            role: re.compile(rf"(?<!\w){words.any_of(phrases)} {possessive}$")
            for role, phrases in (
                ("from", person["from_before"]),
                ("for", person["for_before"]),
                ("with", person["with_before"] + spanish["turn"]["next"]),
            )
        }
        self.after = re.compile(rf"\s+{words.any_of(person['from_after'])}(?!\w)")
        counterparty = words.any_of(person["counterparty_before"])
        self.counterparty_before = re.compile(rf"(?<!\w){counterparty} {possessive}$")
        self.counterparty_after = re.compile(rf"\s+{words.any_of(person['counterparty_after'])}(?!\w)")
        self.debtor_after = re.compile(rf"\s+{words.any_of(person['debtor_after'])}(?!\w)")

    def all_of(self, start, end):
        """Every role of a name: who is reminded of their debt is also its counterparty."""
        role = self.of(start, end)
        if self.has_money and role != "counterparty" and self.debtor_after.match(self.folded, end):
            return [role, "counterparty"]
        return [role]

    def _is_counterparty(self, start, end):
        """Whether it is money's counterparty: «tela rosa» names no one, «a rosa» and «Rosa» do."""
        return (
            self.text[start].isupper()
            or bool(self.counterparty_before.search(self.folded, max(0, start - _REACH), start))
            or bool(self.counterparty_after.match(self.folded, end))
        )

    def of(self, start, end):
        """The role the words around a name give; none: the counterparty of money, else no role."""
        if self.after.match(self.folded, end):
            return "from"
        for role, pattern in self.before.items():
            if pattern.search(self.folded, max(0, start - _REACH), start):
                return role
        return "counterparty" if self.has_money and self._is_counterparty(start, end) else None


def _unknown(
    text: str, folded: str, person: dict, places_after: list[str], taken: list[tuple[int, int]]
) -> list[tuple[str, int, int]]:
    """(name, start, end) of the capitalised names the words around them say are people.

    One right after `places_after` is where a trip goes.
    """
    before = words.any_of(person["unknown_before"])
    after = words.any_of(person["unknown_after"])
    # The dates are spaces by now, so «viajo el 31 a» is found too.
    places = words.any_of(places_after).replace("\\ ", r"\s+")
    place = re.compile(rf"(?<!\w){places}\s+$")
    found = {}
    for pattern in (
        rf"(?<!\w){before} (?=(?P<name>{_NAME}))",
        rf"(?<!\w)(?=(?P<name>{_NAME}) {after}(?!\w))",
    ):
        for match in re.finditer(pattern, folded):
            start, end = match.span("name")
            if place.search(folded, max(0, start - _REACH), start):
                continue
            capitals = []
            for word in text[start:end].split():
                if not word[0].isupper():
                    break
                capitals.append(word)
            name = " ".join(capitals)
            end = start + len(name)
            if name and not any(start < other_end and other_start < end for other_start, other_end in taken):
                found[start] = (name, start, end)
    return [found[start] for start in sorted(found)]


def _lock_word(spanish):
    lock = spanish["lock"]
    return rf"(?:{words.any_of(lock['marks'])}|{words.any_of(lock['words'])}(?!\w))"


def _lock(folded, spanish):
    """The match of the lock that starts a message, or None."""
    return re.match(rf"\s*{_lock_word(spanish)}[:,]?", folded)


def is_locked(text):
    """Whether the message starts with a lock mark or word."""
    return bool(_lock(words.fold(text), words.load()))


def names_lock(text):
    """Whether a lock mark or word is anywhere in the message."""
    spanish = words.load()
    return bool(re.search(rf"(?<!\w){_lock_word(spanish)}", words.fold(text)))


def read(text, people, projects, categories, has_money):
    """The lock, people, project and category of a message.

    `people` are (id, names), `projects` (id, name) and `categories` (id, words). Names stay in the title.
    """
    spanish = words.load()
    folded = words.fold(text)
    found = []

    if match := _lock(folded, spanish):
        found.append(Found("lock", True, *match.span()))

    roles = _Roles(text, folded, spanish, has_money)
    spellings = _spellings(people)
    taken = []
    for match in _named(folded, spellings):
        if _runs_on(text, match.end(), spanish["date"], spellings):
            continue
        taken.append(match.span())
        people_ids = tuple(spellings[" ".join(match[0].split())])
        for role in roles.all_of(*match.span()):
            if role:
                value = {"people": people_ids, "role": role}
                found.append(Found("person", value, match.start(), match.start()))
    places_after = spanish["trip"]["destination_before"]
    for name, start, end in _unknown(text, folded, spanish["person"], places_after, taken):
        for role in roles.all_of(start, end):
            found.append(Found("new_person", {"name": name, "role": role}, start, start))

    named = [
        (match.start(), project_id)
        for project_id, name in projects
        if (match := re.search(rf"(?<!\w){words.any_of([name])}(?!\w)", folded))
    ]
    if named:
        start, project_id = min(named, key=lambda each: each[0])
        found.append(Found("project", {"project": project_id}, start, start))

    worded = [
        (match.start(), category_id)
        for category_id, listed in categories
        if listed and (match := re.search(rf"(?<!\w){words.any_of(listed)}(?:es|s)?(?!\w)", folded))
    ]
    if worded:
        start, category_id = min(worded, key=lambda each: each[0])
        found.append(Found("category", {"category": category_id}, start, start))
    # A name said again in the same role adds nothing: one part per kind, person or name and role.
    once = {}
    for each in found:
        once.setdefault((each.kind, words.fold(str(each.value))), each)
    return list(once.values())
