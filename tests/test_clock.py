import ast
import re
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

import brain
from brain.clock import FixedClock, SystemClock

NOON = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

IN_PYTHON = re.compile(r"datetime\.now\(|date\.today\(|datetime\.today\(|utcnow|time\.time(_ns)?\(")
IN_SQL = re.compile(
    r"\bnow\s*\(|\b(current_date|current_time|current_timestamp|localtime|localtimestamp|clock_timestamp|statement_timestamp|transaction_timestamp)\b",
    re.IGNORECASE,
)


def reads_of_the_time(name, source):
    """What in one file asks for the current time instead of using a clock."""
    if name.endswith(".sql"):
        return [match[0] for match in IN_SQL.finditer(source)]
    found = [match[0] for match in IN_PYTHON.finditer(source)]
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            # `clock.now()` and `datetime.now(` are Python, not SQL.
            text = re.sub(r"\.now\(", "", node.value)
            found += [match[0] for match in IN_SQL.finditer(text)]
    return found


@pytest.mark.parametrize("clock", [SystemClock(), FixedClock(NOON)])
def test_both_clocks_return_aware_utc(clock):
    assert clock.now().utcoffset() == timedelta(0)


def test_a_fixed_clock_moves_only_when_told():
    clock = FixedClock(NOON)
    assert clock.now() == clock.now() == NOON

    clock.advance(timedelta(hours=1))
    assert clock.now() == NOON + timedelta(hours=1)

    clock.set(NOON - timedelta(days=1))
    assert clock.now() == NOON - timedelta(days=1)


def test_a_fixed_clock_converts_another_zone_to_utc():
    lima = datetime(2026, 1, 1, 7, 0, tzinfo=timezone(timedelta(hours=-5)))

    assert FixedClock(lima).now().isoformat() == "2026-01-01T12:00:00+00:00"


@pytest.mark.parametrize("make", [FixedClock, FixedClock(NOON).set])
def test_a_naive_time_is_refused(make):
    with pytest.raises(ValueError):
        make(datetime(2026, 1, 1))


@pytest.mark.parametrize(
    "name, source",
    [
        ("a.py", "x = datetime.now(UTC)"),
        ("a.py", "x = date.today()"),
        ("a.py", "x = datetime.utcnow()"),
        ("a.py", "x = time.time()"),
        ("a.py", "x = time.time_ns()"),
        ("a.py", "x = datetime.today()"),
        ("a.sql", "SELECT statement_timestamp()"),
        ("a.sql", "SELECT transaction_timestamp()"),
        ("a.py", "q = 'SELECT now()'"),
        ("a.py", "q = f'SELECT {x}, CURRENT_DATE'"),
        ("a.sql", "DEFAULT clock_timestamp()"),
        ("a.sql", "SELECT pg_catalog.now()"),
        ("a.sql", "SELECT localtimestamp"),
    ],
)
def test_the_guard_sees_a_read_of_the_time(name, source):
    assert reads_of_the_time(name, source)


def test_the_guard_allows_a_passed_clock():
    assert reads_of_the_time("a.py", "x = clock.now()\ny = self.clock.now()") == []


def test_only_the_clock_module_reads_the_time():
    package = Path(brain.__file__).parent
    found = {
        path.relative_to(package).as_posix(): reads
        for path in sorted([*package.rglob("*.py"), *package.rglob("*.sql")])
        if path != package / "clock.py" and (reads := reads_of_the_time(path.name, path.read_text(encoding="utf-8")))
    }

    assert found == {}
