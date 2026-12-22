"""Our own Spanish rules on top of dateparser. Written before the first run; do not tune."""
import calendar
import datetime as dt
import re

from dateparser.search import search_dates

TODAY = dt.date(2026, 12, 22)
MONTHS = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
WEEKDAYS = "lunes martes miércoles jueves viernes sábado domingo".split()
NUMBERS = {"un": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7}
UNITS = {"hora": "hour", "día": "day", "dia": "day", "semana": "week", "mes": "month", "año": "year"}
UNIT = r"(hora|d[ií]a|semana|mes|año)(?:s|es)?"
NUM = r"(\d+|" + "|".join(NUMBERS) + ")"
MONEY = re.compile(r"(s/\.?\s*|\$\s*)?\b\d+([.,]\d+)?\s*(soles|sol|d[oó]lares|usd|pen)\b", re.I)


def num(word):
    return NUMBERS.get(word) or int(word)


def dp(text):
    found = search_dates(text, languages=["es"], settings={
        "RELATIVE_BASE": dt.datetime(2026, 12, 22, 12), "PREFER_DATES_FROM": "future",
        "TIMEZONE": "America/Lima", "DATE_ORDER": "DMY"})
    return [(s, d.date()) for s, d in found or []]


def month_date(day, month):
    d = dt.date(TODAY.year, month, day)
    return d if d >= TODAY else d.replace(year=TODAY.year + 1)


def next_day_of_month(day):
    year, month = TODAY.year, TODAY.month
    while True:
        if day <= calendar.monthrange(year, month)[1] and dt.date(year, month, day) >= TODAY:
            return dt.date(year, month, day)
        year, month = year + month // 12, month % 12 + 1


def one(d):
    return [d.isoformat(), d.isoformat()]


def anchor(text):
    """A plain date in the text: 'N de mes', 'el N', or whatever dateparser finds."""
    if m := re.search(r"\b(\d{1,2}) de (" + "|".join(MONTHS) + r")\b", text):
        return month_date(int(m[1]), MONTHS.index(m[2]) + 1)
    if m := re.search(r"\b(?:el|al|del) (\d{1,2})\b", text):
        return next_day_of_month(int(m[1]))
    found = dp(text)
    return found[0][1] if found else None


def parse(line):
    text = MONEY.sub(" ", line.lower())
    if m := re.search(rf"\bcada {NUM} o {NUM} {UNIT}", text):
        return {"repeat": f"{num(m[1])}-{num(m[2])} {UNITS[m[3]]}"}
    if m := re.search(rf"\b(?:cada|todos los|todas las) (?:{NUM} )?{UNIT}", text):
        return {"repeat": f"{num(m[1]) if m[1] else 1} {UNITS[m[2]]}"}
    if m := re.search(r"\b(?:los|cada) (" + "|".join(WEEKDAYS) + r")\b", text):
        day = "monday tuesday wednesday thursday friday saturday sunday".split()[WEEKDAYS.index(m[1])]
        return {"repeat": f"1 week {day}"}
    if re.search(r"lo antes posible|cuanto antes|urgente", text):
        return {}
    if m := re.search(rf"\b{NUM} {UNIT} antes\b(.*)", text):
        base = anchor(m[3]) if re.search(r"\d", m[3]) else None
        base = base or anchor(text[:m.start()])
        if base and UNITS[m[2]] in ("day", "week"):
            return {"date": one(base - dt.timedelta(**{UNITS[m[2]] + "s": num(m[1])}))}
    if re.search(r"fin(?:es|al)? de año", text):
        return {"date": one(dt.date(TODAY.year, 12, 31))}
    if m := re.search(r"\b(principios|inicios|mediados|fines|finales|fin) de (mes|" + "|".join(MONTHS) + r")\b", text):
        month = TODAY.month if m[2] == "mes" else MONTHS.index(m[2]) + 1
        year = TODAY.year + (month < TODAY.month)
        last = calendar.monthrange(year, month)[1]
        lo, hi = {"principios": (1, 10), "inicios": (1, 10), "mediados": (11, 20),
                  "fines": (21, last), "finales": (21, last), "fin": (last, last)}[m[1]]
        return {"date": [dt.date(year, month, lo).isoformat(), dt.date(year, month, hi).isoformat()]}
    if re.search(r"pasado mañana", text):
        return {"date": one(TODAY + dt.timedelta(days=2))}
    if m := re.search(rf"\ben {NUM} (d[ií]a|semana)s?", text):
        days = num(m[1]) * (7 if m[2] == "semana" else 1)
        return {"date": one(TODAY + dt.timedelta(days=days))}
    if m := re.search(r"pr[oó]ximo (" + "|".join(WEEKDAYS) + r")\b", text):
        ahead = (WEEKDAYS.index(m[1]) - TODAY.weekday()) % 7 or 7
        return {"date": one(TODAY + dt.timedelta(days=ahead))}
    base = anchor(text)
    return {"date": one(base)} if base else {}
