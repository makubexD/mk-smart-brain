"""The holiday file and its loader (spec-availability.md section 3, V15)."""

from datetime import date
from pathlib import Path

import pytest

from brain import holidays

TODAY = date(2030, 12, 31)


@pytest.mark.parametrize(
    "years, missing",
    [
        ([2030], [2031]),
        ([2031], [2030]),
        ([], [2030, 2031]),
        ([2030, 2031], []),
    ],
)
def test_missing_years(years, missing):
    rows = {date(year, 1, 1): "Invented" for year in years}

    assert holidays.missing_years(rows, TODAY) == missing


def written(tmp_path, text):
    path = tmp_path / "holidays.csv"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_good_file_is_read(tmp_path):
    path = written(tmp_path, "date,name\n2030-05-02,Día inventado\n")

    assert holidays.load(path) == {date(2030, 5, 2): "Día inventado"}


@pytest.mark.parametrize(
    "text",
    [
        "",
        "day,name\n2030-01-01,A\n",
        "date\n2030-01-01\n",
        "date,name\n2030-02-30,A\n",
        "date,name\nsoon,A\n",
        "date,name\n2030-01-01,A\n2030-01-01,B\n",
        "date,name\n2030-01-01,\n",
        "date,name\n2030-01-01,  \n",
        "date,name\n2030-01-01\n",
        "date,name\n2030-01-01,A,B\n",
    ],
)
def test_a_bad_file_is_refused(tmp_path, text):
    with pytest.raises(ValueError):
        holidays.load(written(tmp_path, text))


@pytest.mark.parametrize("day", ["soon", "2030-02-30", "20300101", "2030-W01-4"])
def test_a_bad_date_names_the_file_and_line(tmp_path: Path, day: str) -> None:
    with pytest.raises(ValueError, match="holidays.csv, line 2"):
        holidays.load(written(tmp_path, f"date,name\n{day},A\n"))


def test_the_shipped_file():
    rows = holidays.load()

    assert list(rows) == sorted(rows)
    assert {day.year for day in rows} >= {2026, 2027}
    for year in (2026, 2027):
        assert date(year, 1, 1) in rows
        assert date(year, 7, 28) in rows
