"""The people, project, category and lock a message names (spec section 5). The words are in rules/es.toml."""

import re
from collections.abc import Callable, Iterator

from brain import words
from brain.lists import MAX_NAME
from brain.words import Found

# The most characters role words take before a name; looking no further keeps a long message quick.
_REACH = 60
# A capitalised word, or two: «Carla», «Carla Paz».
_NAME = r"\w+(?: \w+)?"
# Letters only: a digit, or the spaces where a date was, ends a project's name.
_LETTERS = r"[^\W\d_]+"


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


def _next_name(text: str, end: int, date_words: dict) -> str | None:
    """The capitalised word right after `end`, folded, unless it names a day or month."""
    match = re.compile(r" (\w+)").match(text, end)
    if not match or not (len(match[1]) > 1 and match[1].istitle()):
        return None
    word = words.fold(match[1])
    listed = [*date_words["weekdays"], *date_words["months"], *date_words["relative"], *date_words["articles"]]
    return word if word not in {words.fold(each) for each in listed} else None


def _runs_on(text, end, date_words, spellings):
    """Whether a further capitalised word makes the name another one: «Ana María» is not Ana."""
    word = _next_name(text, end, date_words)
    return bool(word) and word not in spellings


def _mine(person: dict) -> str:
    """A pattern for «mi» and the space after it, before a relative."""
    return rf"(?<!\w){words.any_of(person['possessive'])} "


class _Roles:
    def __init__(self, text: str, folded: str, spanish: dict, has_money: bool, held: bool) -> None:
        self.text = text
        self.folded = folded
        self.has_money = has_money
        person = spanish["person"]
        # «escribir a mi tía Carla»: a relative may stand between the role words and the name.
        possessive = rf"(?:{words.any_of(person['possessive'])} (?:{words.any_of(person['kin'])} )?)?"
        self.held = held
        said_before = person["kept_from" if held else "paid_to"]
        self.kin_before = re.compile(rf"(?<!\w){words.any_of(said_before)} {_mine(person)}$")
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

    def all_of(self, start, end, kin=False):
        """Every role of a name: who is reminded of their debt is also its counterparty."""
        role = self.of(start, end, kin)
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

    def _is_kins_money(self, start: int, end: int) -> bool:
        """Whether the money is the relative's: «la torta de mi hermana» says nothing about who is owed."""
        if self.kin_before.search(self.folded, max(0, start - _REACH), start):
            return True
        return not self.held and bool(self.counterparty_after.match(self.folded, end))

    def of(self, start, end, kin=False):
        """The role the words around a name give; none: the counterparty of money, else no role. `kin` says the
        name is a relative's word, which money claims only where the words say whose it is or to whom it goes.
        """
        if self.after.match(self.folded, end):
            return "from"
        for role, pattern in self.before.items():
            if pattern.search(self.folded, max(0, start - _REACH), start):
                return role
        claims = self._is_kins_money if kin else self._is_counterparty
        return "counterparty" if self.has_money and claims(start, end) else None


def _unknown(
    text: str, folded: str, spanish: dict, taken: list[tuple[int, int]], held: bool
) -> list[tuple[str, int, int, bool]]:
    """(name, start, end, offer_only) of the capitalised names the words around them say are people.

    One right after `places_after` is where a trip goes. `offer_only` names get no role.
    """
    person, places_after = spanish["person"], spanish["trip"]["destination_before"]
    # «me debe S/ 50»: a currency symbol is no name.
    amount = re.compile(words.amount_pattern(spanish))
    before = words.any_of(person["unknown_before"])
    after = words.any_of(person["unknown_after"])
    # The dates are spaces by now, so «viajo el 31 a» is found too.
    places = words.any_of(places_after).replace("\\ ", r"\s+")
    place = re.compile(rf"(?<!\w){places}\s+$")
    no_names = {words.fold(each) for key in ("not_names", "adverbs", "possessive") for each in person[key]}
    found = {}
    kept_of = [rf"(?<!\w){words.any_of(person['kept_from'])} (?=(?P<name>{_NAME}))"] if held else []
    openers = {words.fold(each) for each in person["sentence_openers"]}
    opens = rf"(?<!\w)(?=(?P<name>{_NAME}) {after}(?!\w))"
    clause, obliged = words.any_of(person["clause_before"]), words.any_of(person["obliged_after"])
    obliges = rf"(?<!\w){clause} (?=(?P<name>{_NAME}) {obliged}(?!\w))"
    # All in capitals, a capital says nothing: «LO QUE SE DEBE PAGAR» names no one.
    clauses = [] if text.isupper() else [obliges]
    for pattern in (
        # «2 mil soles de Nora»: only money kept says «de» before whose it is.
        *kept_of,
        # «mi tía Carla»: the name right after a relative is the person.
        rf"{_mine(person)}{words.any_of(person['kin'])} (?=(?P<name>{_NAME}))",
        rf"(?<!\w){before} (?=(?P<name>{_NAME}))",
        opens,
        *clauses,
    ):
        skipped = no_names | openers if pattern in (opens, obliges) else no_names
        for match in re.finditer(pattern, folded):
            start, end = match.span("name")
            # «Todavía me debe»: the capital is the sentence's. «Ya Nora»: the name starts after it.
            while start < end and folded[start:end].split()[0] in skipped:
                after_it = folded.find(" ", start, end)
                start = end if after_it < 0 else after_it + 1
            if start == end:
                continue
            if place.search(folded, max(0, start - _REACH), start) or amount.match(folded, start):
                continue
            capitals = []
            for word in text[start:end].split():
                if not word[0].isupper():
                    break
                capitals.append(word)
            name = " ".join(capitals)
            end = start + len(name)
            if not name or any(start < other_end and other_start < end for other_start, other_end in taken):
                continue
            # A name that other words also give keeps the role those give it.
            if pattern != obliges or start not in found:
                found[start] = (name, start, end, pattern == obliges)
    # «Nora Ruiz me debe»: the surname alone is found too, and is no second person.
    kept: list[tuple[str, int, int, bool]] = []
    for start in sorted(found):
        if not kept or start >= kept[-1][2]:
            kept.append(found[start])
    return kept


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


def _relatives(text: str, folded: str, spanish: dict, roles: _Roles, spellings: dict, taken: list) -> list[Found]:
    """«mi» and a relative whose word no known name is, where the words around it give a role. A known person with
    another of the relative's words is them: «mi madre» is who was saved as «mamá».
    """
    person = spanish["person"]
    kin = words.folded_keys(person["kin"])
    found = []
    for match in re.finditer(rf"{_mine(person)}(?P<kin>{words.any_of(kin)})(?!\w)", folded):
        start, end = match.span("kin")
        if _next_name(text, end, spanish["date"]) or any(start < last and first < end for first, last in taken):
            continue
        saved = kin[match["kin"]]
        also = saved.get("also", [])
        others = [words.fold(each) for each in (saved["name"], *also)]
        people_ids = tuple(dict.fromkeys(each for other in others for each in spellings.get(other, ())))
        kind, who = "new_person", {"name": saved["name"], "words": also}
        if people_ids:
            kind, who = "person", {"people": people_ids}
        for role in roles.all_of(start, end, kin=True):
            if role:
                found.append(Found(kind, {**who, "role": role}, start, start))
    return found


class _ProjectName:
    """Finds where the name of a project that does not exist yet starts and ends."""

    def __init__(self, text: str, folded: str, rules: dict) -> None:
        self.text = text
        self.folded = folded
        self.most_more_words = rules["max_more_words"]
        self.joins = {words.fold(each) for each in rules["joins"]}
        self.no_words = {words.fold(each) for each in rules["not_a_name"]} | self.joins
        self.describes = {words.fold(each) for each in rules["describes"]}
        self.all_capitals = text.isupper()
        self.leads = re.compile(rf"(?<!\w){words.any_of(rules['leads'])}(?!\w)")
        self.named = re.compile(rf"(?<!\w){words.any_of(rules['named'])}(?!\w)")
        self.word = re.compile(rf" ({_LETTERS})(?!\w)")
        self.joined = re.compile(rf" {words.any_of(rules['joins'])} ({_LETTERS})(?!\w)")
        # Punctuation, the end, or the spaces where a date was.
        self.phrase_end = re.compile(r" *(?:$|[^\w ])|  ")

    def _is_title(self, word: re.Match[str]) -> bool:
        """Whether the word is written as part of a name, though listed. A message all in capitals says nothing."""
        written = self.text[word.start(1) : word.end(1)]
        return not self.all_capitals and written.istitle() and word[1] not in self.joins

    def _next(self, pattern: re.Pattern[str], end: int, title_counts: bool = True) -> re.Match[str] | None:
        match = pattern.match(self.folded, end)
        if not match or (match[1] in self.no_words and not (title_counts and self._is_title(match))):
            return None
        return match

    def _is_capital(self, word: re.Match[str]) -> bool:
        return self.text[word.start(1)].isupper()

    def _extended(self, end: int, takes: Callable[[re.Match[str]], bool], joins: bool) -> int:
        """The end of a name that goes on with the words `takes` accepts and, with `joins`, join-and-word pairs."""
        for _ in range(self.most_more_words):
            more = self._next(self.joined, end) if joins else None
            if not more:
                word = self._next(self.word, end)
                more = word if word and takes(word) else None
            if not more:
                break
            end = more.end()
        return end

    def _after_lead(self, end: int) -> tuple[int, int] | None:
        if first := self._next(self.joined, end, title_counts=False):
            return first.start(1), self._extended(first.end(), lambda _: True, joins=True)
        first = self._next(self.word, end)
        if not first or (first[1] in self.describes and not self._is_title(first)):
            return None
        if self._is_capital(first):
            return first.start(1), self._extended(first.end(), self._is_capital, joins=False)
        return (first.start(1), first.end()) if self.phrase_end.match(self.folded, first.end()) else None

    def spans(self) -> Iterator[tuple[int, int]]:
        """Every candidate: those after a lead first, then those that start with a word of `named`."""
        for lead in self.leads.finditer(self.folded):
            if span := self._after_lead(lead.end()):
                yield span
        for named in self.named.finditer(self.folded):
            yield named.start(), self._extended(named.end(), self._is_capital, joins=True)


def _new_project(
    text: str, folded: str, spanish: dict, projects: list[tuple[object, str]], spellings: dict
) -> Found | None:
    """The first candidate that is not too long nor taken."""
    finder = _ProjectName(text, folded, spanish["project"])
    listed = finder.no_words | finder.describes
    for start, end in finder.spans():
        name = text[start].upper() + text[start + 1 : end]
        # «Proyecto Final» typed as a title names nothing.
        if all(word in listed for word in words.fold(name).split()):
            continue
        if len(name) <= MAX_NAME and not _is_taken(name, projects, spellings):
            return Found("new_project", {"name": name}, start, start)
    return None


def _is_taken(name: str, projects: list[tuple[object, str]], spellings: dict) -> bool:
    """Whether a known person goes by these words, or a known project's name starts with them."""
    folded = words.fold(name)
    if folded in spellings:
        return True
    start = f"{folded} "
    return any(f"{words.fold(known)} ".startswith(start) for _, known in projects)


def read(text, people, projects, categories, has_money, held: bool = False, unread: str | None = None):
    """The lock, people, project and category of a message.

    `people` are (id, names), `projects` (id, name) and `categories` (id, words). Names stay in the title. `held`
    says the money is kept for someone. `unread` is the text with what was already read as spaces, so no new
    project is named with it.
    """
    spanish = words.load()
    folded = words.fold(text)
    found = []

    if match := _lock(folded, spanish):
        found.append(Found("lock", True, *match.span()))

    roles = _Roles(text, folded, spanish, has_money, held)
    spellings = _spellings(people)
    taken = []
    kin = words.folded_keys(spanish["person"]["kin"])
    mine = re.compile(rf"{_mine(spanish['person'])}$")
    for match in _named(folded, spellings):
        # «mi tía Rosa» is Rosa, though someone is saved as «Tía».
        if match[0] in kin and mine.search(folded, 0, match.start()) and _next_name(text, match.end(), spanish["date"]):
            continue
        if _runs_on(text, match.end(), spanish["date"], spellings):
            continue
        taken.append(match.span())
        people_ids = tuple(spellings[" ".join(match[0].split())])
        for role in roles.all_of(*match.span()):
            if role:
                value = {"people": people_ids, "role": role}
                found.append(Found("person", value, match.start(), match.start()))
    after_kin = re.compile(rf"{_mine(spanish['person'])}{words.any_of(kin)} $")
    for name, start, end, offer_only in _unknown(text, folded, spanish, taken, held):
        for role in [None] if offer_only else roles.all_of(start, end):
            # «el perro de mi tía Carla» is about the dog.
            if not role and after_kin.search(folded, 0, start):
                continue
            found.append(Found("new_person", {"name": name, "role": role}, start, start))

    found += _relatives(text, folded, spanish, roles, spellings, taken)

    named = [
        (match.start(), project_id)
        for project_id, name in projects
        if (match := re.search(rf"(?<!\w){words.any_of([name])}(?!\w)", folded))
    ]
    if named:
        start, project_id = min(named, key=lambda each: each[0])
        found.append(Found("project", {"project": project_id}, start, start))
    else:
        rest = text if unread is None else unread
        if new := _new_project(rest, words.fold(rest), spanish, projects, spellings):
            found.append(new)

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
