"""National holidays, from a file in the repository (spec-availability.md section 3)."""

import csv
from datetime import date
from pathlib import Path

PE = Path(__file__).parent / "data" / "holidays" / "PE.csv"


def load(path=PE):
    """The holidays of the file, as `{date: name}` in the file's order."""
    with path.open(encoding="utf-8", newline="") as file:
        rows = list(csv.reader(file))
    if not rows or rows[0] != ["date", "name"]:
        raise ValueError(f"{path.name}: the header is not date,name")

    holidays = {}
    for number, row in enumerate(rows[1:], start=2):
        if len(row) != 2 or not row[1].strip():
            raise ValueError(f"{path.name}, line {number}: expected a date and a name")
        day = date.fromisoformat(row[0])
        if day in holidays:
            raise ValueError(f"{path.name}, line {number}: {day} is repeated")
        holidays[day] = row[1]
    return holidays


def missing_years(holidays, today):
    """Which of this year and the next have no rows."""
    listed = {day.year for day in holidays}
    return [year for year in (today.year, today.year + 1) if year not in listed]
