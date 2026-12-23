"""Score dateparser (bare, with rules) and Duckling on cases.json. Usage: run.py [duckling_url]"""
import datetime as dt
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

import rules

HERE = Path(__file__).parent
CASES = json.loads((HERE / "cases.json").read_text())


def bare(line):
    found = rules.dp(line)
    return {"dates": [d.isoformat() for _, d in found]}


def duckling_raw(url, line):
    reftime = int(dt.datetime(2026, 12, 22, 17, tzinfo=dt.timezone.utc).timestamp() * 1000)
    body = urllib.parse.urlencode({"text": line, "locale": "es_ES", "tz": "America/Lima",
                                   "reftime": reftime, "dims": '["time","duration"]'}).encode()
    with urllib.request.urlopen(f"{url}/parse", body, timeout=20) as r:
        return json.load(r)


def span(value):
    """(first day, last day) of a Duckling time value; open ends give their one side."""
    if value["type"] == "value":
        start = dt.date.fromisoformat(value["value"][:10])
        step = {"week": 6}.get(value["grain"], 0)
        if value["grain"] == "month":
            step = 27
        return start, start + dt.timedelta(days=step)
    ends = []
    if "from" in value:
        ends.append(dt.date.fromisoformat(value["from"]["value"][:10]))
    if "to" in value:
        to = value["to"]
        day = dt.date.fromisoformat(to["value"][:10])
        if to["grain"] == "day" and "from" in value:
            day -= dt.timedelta(days=1)
        ends.append(day)
    return ends[0], ends[-1]


def in_range(first, last, case):
    ranges = [case["date"]] + ([case["alt"]] if "alt" in case else [])
    return any(lo <= first.isoformat() and last.isoformat() <= hi for lo, hi in ranges)


def score_bare(case, out):
    if "repeat" in case:
        return False
    if case.get("none"):
        return not out["dates"]
    return any(in_range(dt.date.fromisoformat(d), dt.date.fromisoformat(d), case) for d in out["dates"])


def score_rules(case, out):
    if "repeat" in case:
        return out.get("repeat") == case["repeat"]
    if case.get("none"):
        return not out
    if "date" not in out:
        return False
    return in_range(*(dt.date.fromisoformat(d) for d in out["date"]), case)


def score_duckling(case, out):
    times = [e for e in out if e["dim"] == "time"]
    if "repeat" in case:
        return False
    if case.get("none"):
        return not times
    return any(in_range(*span(e["value"]), case) for e in times)


arms = {"dateparser": (bare, score_bare), "dateparser+rules": (rules.parse, score_rules)}
if len(sys.argv) > 1:
    arms["duckling"] = (lambda line: duckling_raw(sys.argv[1], line), score_duckling)

results = []
for case in CASES:
    row = {"id": case["id"]}
    for name, (parse, score) in arms.items():
        out = parse(case["text"])
        row[name] = {"ok": score(case, out), "out": out}
    results.append(row)

(HERE / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1) + "\n")
for row in results:
    print(row["id"], " ".join(f"{n}={'ok' if row[n]['ok'] else 'NO'}" for n in arms))
for n in arms:
    for p in "CH":
        print(n, p, sum(r[n]["ok"] for r in results if r["id"][0] == p))
