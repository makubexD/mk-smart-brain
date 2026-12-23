"""National holidays, from a file in the repository (spec-availability.md section 3)."""

import csv
from collections.abc import Mapping
from datetime import date
from pathlib import Path

PE = Path(__file__).parent / "data" / "holidays" / "PE.csv"


def load(path: Path = PE) -> dict[date, str]:
    """The holidays of the file, as `{date: name}` in the file's order."""
    with path.open(encoding="utf-8", newline="") as file:
        rows = list(csv.reader(file))
    if not rows or rows[0] != ["date", "name"]:
        raise ValueError(f"{path.name}: the header is not date,name")

    holidays = {}
    for number, row in enumerate(rows[1:], start=2):
        if len(row) != 2 or not row[1].strip():
            raise ValueError(f"{path.name}, line {number}: expected a date and a name")
        day = _day(row[0], f"{path.name}, line {number}")
        if day in holidays:
            raise ValueError(f"{path.name}, line {number}: {day} is repeated")
        holidays[day] = row[1]
    return holidays


def _day(text: str, where: str) -> date:
    """A date written as YYYY-MM-DD: `fromisoformat` alone also takes other shapes."""
    try:
        day = date.fromisoformat(text)
    except ValueError as err:
        raise ValueError(f"{where}: {text!r} is not a date") from err
    if day.isoformat() != text:
        raise ValueError(f"{where}: {text!r} is not written as YYYY-MM-DD")
    return day


def missing_years(holidays: Mapping[date, str], today: date) -> list[int]:
    """Which of this year and the next have no rows."""
    listed = {day.year for day in holidays}
    return [year for year in (today.year, today.year + 1) if year not in listed]
