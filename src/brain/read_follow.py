"""How a message asks to be followed up: when, how often and with whom (spec section 4)."""

import re
from collections.abc import Sequence
from datetime import timedelta

from brain import words
from brain.words import Found

# The longest repeat or pace `follow-up` takes.
_MOST_UNITS = 1000
_TURN_DAYS = 7
# The most characters before a pay phrase looked at for a question.
_ASKING_REACH = 60
# A reading of words that say nothing: unlike None, their start is not refused.
_NOTHING = ("nothing", None, None)


class _PayPhrases:
    """Tells whether a pay phrase of a message waits for the pay. A wrong wait would silence the reminder."""

    def __init__(self, said: str, spanish: dict, names: Sequence[str]) -> None:
        wait = spanish["wait"]
        self.said = said
        self.folded = words.fold(said)
        # Letter by letter, so a position still points into it: «İ» lowers to two characters.
        self.written = "".join(character.lower()[0] for character in said)
        self.question = wait["question"]
        self.asked = _asking(spanish)
        # Looked for once: the message may hold many pay phrases.
        self.asks_anywhere = bool(_verbs(spanish, "asking_anywhere").search(self.written))
        earlier = _verbs(spanish, "asking_before").search(self.written)
        self.first_ask = earlier.start() if earlier else len(said)
        self.explains = re.compile(rf"(?<!\w){words.any_of(spanish['title']['date_before'])}\s+$")
        self.times = _times(spanish)
        other = words.any_of(wait["pay_named"] + wait["pronouns"] + wait["also_after"] + spanish["title"]["wait_also"])
        # The end or a mark that closes: a quote, a bracket or a sign opens what is collected.
        self.follows = re.compile(rf"\s*(?:$|[.,;:!?)…\n]|[-–—](?=\s))|\s+{other}(?!\w)")
        joined = words.any_of(spanish["repeat"]["and"])
        self.infinitive = re.compile(rf"\s+(?:{joined} )?(?P<word>{words.BARE_INFINITIVE})(?!\w)")
        known = [word for name in names for word in words.fold(name).split()]
        self.not_infinitives = {*map(words.fold, wait["not_infinitives"]), *known}
        self.request = re.compile(words.remind_verbs(spanish))
        self.hanging = re.compile(rf"\s+{words.any_of(spanish['title']['request_hanging'])}(?!\w)")

    def waits(self, start: int, end: int) -> bool:
        if self._asks_when(start, end):
            return False
        # «cuando cobre el viernes el alquiler»: what follows a time is looked at too.
        after = self.times.match(self.folded, end).end()
        if self.follows.match(self.folded, after) or self._infinitive_at(after):
            return True
        # «recuérdame cuando me paguen que …»: the «que» belongs to the request.
        return bool(self.request.match(self.folded, start) and self.hanging.match(self.folded, end))

    def _infinitive_at(self, at: int) -> bool:
        match = self.infinitive.match(self.folded, at)
        if not match or match["word"] in self.not_infinitives:
            return False
        # A name ends like an infinitive too («Javier»), so it is not one when written as a name.
        written = self.said[match.start("word") : match.end("word")]
        return not (written[0].isupper() and not self.said.isupper())

    def _asks_when(self, start: int, end: int) -> bool:
        """Whether the words ask when the pay comes, or explain a date with it."""
        asked_already = self.asks_anywhere or self.first_ask < start
        if asked_already or any(word in self.written[start:end] for word in self.question):
            return True
        reach = max(0, start - _ASKING_REACH)
        return bool(self.asked.search(self.written, reach, start) or self.explains.search(self.folded, reach, start))


def _asking(spanish: dict) -> re.Pattern[str]:
    """The words that, right before «cuando», ask when. Matched with their accents."""
    wait = spanish["wait"]
    asking, endings, not_known, between, adverbs = (
        "|".join(map(re.escape, listed))
        for listed in (
            wait["asking"],
            wait["asking_endings"],
            wait["not_known"],
            wait["asking_between"],
            spanish["person"]["adverbs"],
        )
    )
    # «preguntar en la oficina cuando …», «preguntar al jefe cuando …»: a few words may say where or whom.
    said = rf"(?:(?:{asking})(?:{endings})?|{not_known})(?: (?:{between})(?: \w+){{1,3}}| (?:{adverbs}))?"
    return re.compile(rf"(?<!\w){said}\s+$")


def _verbs(spanish: dict, listed: str) -> re.Pattern[str]:
    """The verbs of a `[wait]` list that ask with other words between: «preguntar a Ana, la contadora, cuando …»."""
    wait = spanish["wait"]
    asking, endings = ("|".join(map(re.escape, wait[key])) for key in (listed, "asking_endings"))
    return re.compile(rf"(?<!\w)(?:{asking})(?:{endings})?(?!\w)")


def _times(spanish: dict) -> re.Pattern[str]:
    """The times said after a pay phrase, any number of them."""
    wait, date, clock = spanish["wait"], spanish["date"], spanish["clock"]
    said_hours = words.any_of([*spanish["numbers"], *wait["more_hours"]])
    # A day or an hour, whole: «el 50%» and «el 50.5%» are neither.
    whole = r"(?!\d| ?%|[.,:/-]\d)"
    number = rf"(?:\d{{1,2}}(?:[/-]\d{{1,2}}(?:[/-]\d{{2,4}})?|[.:]\d\d){whole}|\d+{whole})"
    hour = rf"{words.any_of(wait['before_an_hour'])} (?:{number}|{said_hours})"
    times = rf"(?:{words.any_of(wait['times_after_a'])}|{hour})"
    weekdays = words.any_of(date["weekdays"])
    months = words.any_of(date["months"])
    days = (
        rf"{weekdays}|{words.any_of(date['relative'])}|{words.any_of(date['month_end'] + date['year_end'])}"
        rf"|a {times}|{words.any_of(date['articles'])} (?:{number}|{weekdays}|{times})"
        rf"|{words.any_of(date['in'])} (?:{number}|{said_hours}|{months})"
    )
    periods = [each for listed in clock["periods"].values() for each in listed]
    # What may go on after a day or an hour: «el 5 de enero», «a las 5 y media».
    tails = words.any_of(
        wait["time_words"]
        + wait["time_tails"]
        + periods
        + [f"y {each}" for each in clock["past"]]
        + list(date["units"])
    )
    leads = words.any_of(date["due"] + date["start"])
    one = rf"(?:(?:{leads} )?(?:{days})|{tails}|de {months})(?!\w)"
    return re.compile(rf"(?:\s+{one})*")


def _turn(text, folded, spanish, today):
    """The turn of «esta semana me toca …, la próxima a Ana», which needs both phrases."""
    turn = spanish["turn"]
    first = re.search(rf"(?<!\w){words.any_of(turn['now'] + turn['now_kept'])}(?!\w)", folded)
    if not first:
        return None
    possessive = words.any_of(spanish["person"]["possessive"])
    following = rf"(?<!\w){words.any_of(turn['next'])} (?:{possessive} )?(?P<name>\w+)"
    second = re.compile(following).search(folded, first.end())
    if not second or second["name"] in map(words.fold, turn["not_names"]):
        return None
    name, span = second.span("name"), second.span()
    # «a mi hermano Luis»: the turn is Luis's.
    named = re.compile(r" (\w+)").match(folded, second.end())
    if second["name"] in words.folded_keys(spanish["person"]["kin"]) and named and text[named.start(1)].isupper():
        name, span = named.span(1), (second.start(), named.end())
    value = {"days": _TURN_DAYS, "anchor": today - timedelta(days=today.weekday())}
    return Found("turn", value, *first.span(), also=(span,), name=name)


def _moment(folded, moment, work_words):
    """The office or work moment the words imply; they stay in the title."""
    match = re.search(rf"(?<!\w){words.any_of(moment['call'])} {words.any_of(moment['business'])}(?!\w)", folded)
    value = "office"
    if not match and work_words:
        match = re.search(rf"(?<!\w){words.any_of(work_words)}(?:es|s)?(?!\w)", folded)
        value = "work"
    return Found("moment", value, match.start(), match.start()) if match else None


def read(text, today, work_words=(), refused: list[int] | None = None, said: str | None = None, names=()):
    """What the message says about follow-up, in its order; the first of a kind takes it.

    `work_words` are those of the user's category «trabajo». `refused`, a list, takes the start of each
    repeat that is recognised and not read. `said` is the message as written, where what follows a pay
    phrase is read. `names` are the known people's: none of them is an infinitive there.
    """
    spanish = words.load()
    repeat = spanish["repeat"]
    units = words.folded_keys(repeat["units"])
    numbers = words.folded_keys(spanish["numbers"])
    weekdays = [words.fold(name) for name in spanish["date"]["weekdays"]]
    folded = words.fold(text)

    remind = rf"(?:{words.remind_verbs(spanish)} )?"
    every = words.any_of(repeat["every"])
    every_one = words.any_of(repeat["all"])
    daily = words.any_of(repeat["daily"])
    weekday = f"(?P<weekday>{words.any_of(weekdays)})s?"
    count = rf"\d{{1,9}}|{words.any_of(numbers)}"

    def number(said):
        return numbers.get(said) or int(said)

    def pace(match):
        size = number(match["count"] or "1")
        return ("pace", {"every": size, "unit": "hour"}, None) if 1 <= size <= _MOST_UNITS else None

    def every_weekday(match):
        ahead = (weekdays.index(match["weekday"]) - today.weekday() - 1) % 7 + 1
        value = {"every": 1, "unit": "week", "repeat_from": "date", "up_to": None}
        return "repeat", value, today + timedelta(days=ahead)

    def every_units(match):
        size = number(match["count"] or "1")
        said = match["up_to"] or match["up_to_after"]
        up_to = number(said) if said else None
        if not 1 <= size <= _MOST_UNITS or (up_to is not None and not size < up_to <= _MOST_UNITS):
            return None
        done = up_to is not None or match["at_least"] is not None
        value = {"every": size, "unit": units[match["unit"]], "repeat_from": "done" if done else "date", "up_to": up_to}
        return "repeat", value, None

    every_or_weekly = words.any_of(repeat["every"] + repeat["all"] + repeat["weekly"])
    one_day = words.any_of([word for word, unit in repeat["units"].items() if unit == "day"])
    any_weekday = f"{words.any_of(weekdays)}s?"
    weekly = words.any_of(repeat["weekly"])
    joined = rf"(?:,| {words.any_of(repeat['and'])}) (?:{weekly} )?{any_weekday}"
    # «cada día 5» and «los días 15 de cada mes» name a day of the month; «cada día 5 vasos» is daily.
    # «cada día 1 pastilla» counts a thing; «cada día 1 pago la renta» names the day.
    one_thing = rf"1 {words.any_of(repeat['one_of'])}(?!\w)"
    # «los días 1 y 15 de cada mes»: the second day belongs to it, so that «cada mes» is no repeat of its own.
    more_days = rf"(?:(?:,| {words.any_of(repeat['and'])}) \d{{1,2}}(?![\w:]))*"
    day_of_month = (
        rf"{every_or_weekly} {one_day} (?!{one_thing})\d{{1,2}}(?![\w:])(?! ?(?:am|pm|\w+s)(?!\w))"
        rf"{more_days}(?: de {every_or_weekly} \w+)?"
    )

    def no_repeat(match: re.Match[str]) -> tuple:
        return _NOTHING

    pay_phrases = _PayPhrases(said or text, spanish, names)

    def pay_wait(match: re.Match[str]) -> tuple:
        waits = pay_phrases.waits(match.start(), match.end())
        return ("wait", "pay", None) if waits else _NOTHING

    # (pattern, reading) in order of precedence; a reading gives (kind, value, first day), or None.
    rules = [
        (rf"(?:{daily} )?{every} (?:(?P<count>{count}) )?{words.any_of(repeat['hours'])}", pace),
        (day_of_month, lambda _: None),
        # Two weekdays are more than one repeat holds.
        (rf"{every_or_weekly} {any_weekday}(?:{joined})+", lambda _: None),
        (rf"(?:{every}|{every_one}|{words.any_of(repeat['weekly'])}) {weekday}", every_weekday),
        (
            rf"(?P<at_least>{words.any_of(repeat['at_least'])} )?(?:{every}|{every_one}) "
            rf"(?:(?P<count>{count}) (?:{words.any_of(repeat['or'])} (?P<up_to>{count}) )?)?"
            rf"(?P<unit>{words.any_of(units)})"
            # «cada 2 días o 3»: after the unit, only at the end or before punctuation.
            rf"(?(up_to)|(?: {words.any_of(repeat['or'])} (?P<up_to_after>{count})"
            rf"(?=\s*(?:$|[.,;!?)\n]))(?![.,]\d))?)",
            every_units,
        ),
        (daily, lambda _: ("repeat", {"every": 1, "unit": "day", "repeat_from": "date", "up_to": None}, None)),
        (words.any_of(repeat["escalate"]), lambda _: ("on_ignore", "escalate", None)),
        (words.any_of(repeat["never"]), lambda _: ("on_ignore", "never", None)),
        (
            rf"{words.any_of(repeat['not_urgent'])} (?:{words.any_of(repeat['intensifiers'])} )?"
            rf"{words.any_of(repeat['urgent'])}",
            no_repeat,
        ),
        (words.any_of(repeat["urgent"]), lambda _: ("urgent", True, None)),
        (words.any_of(spanish["moment"]["free"]), lambda _: ("moment", "free", None)),
        (words.any_of(spanish["wait"]["pay"]), pay_wait),
    ]

    taken, found = [], {}
    for pattern, reading in rules:
        for match in re.finditer(rf"(?<!\w){remind}(?:{pattern})(?!\w)", folded):
            start, end = match.span()
            if any(start < other_end and other_start < end for other_start, other_end in taken):
                continue
            taken.append((start, end))
            read_as = reading(match)
            if read_as is None:
                if refused is not None:
                    refused.append(start)
            elif read_as is not _NOTHING:
                kind, value, on = read_as
                if kind not in found or start < found[kind].start:
                    found[kind] = Found(kind, value, start, end, on)
    if turn := _turn(text, folded, spanish, today):
        found["turn"] = turn
    if "moment" not in found and (moment := _moment(folded, spanish["moment"], work_words)):
        found["moment"] = moment
    # The date rules read the words of a trip, so they stay.
    if match := re.search(rf"(?<!\w){words.any_of(spanish['trip']['words'])}(?!\w)", folded):
        found["trip"] = Found("trip", True, match.start(), match.start())
    return sorted(found.values(), key=lambda each: each.start)
