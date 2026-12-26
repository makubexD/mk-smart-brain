"""When a backup is due and which copies stay."""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from brain import backup_schedule as plan
from brain import settings

LIMA = ZoneInfo("America/Lima")
AT = time(3, 0)
SECOND = timedelta(seconds=1)
RETRY = timedelta(minutes=30)


def lima(month: int, day: int, hour: int = 0, minute: int = 0, year: int = 2026) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=LIMA).astimezone(UTC)


# 2026-03-02 is a Monday; 2026-03-01 is a Sunday and the first of the month.
@pytest.mark.parametrize(
    ("frequency", "slot", "previous"),
    [
        ("daily", lima(3, 3, 3), lima(3, 2, 3)),
        ("weekly", lima(3, 2, 3), lima(2, 23, 3)),
        ("monthly", lima(3, 1, 3), lima(2, 1, 3)),
        ("every_6h", lima(3, 3, 9), lima(3, 3, 3)),
    ],
)
def test_the_slot_just_before_at_and_after(frequency: str, slot: datetime, previous: datetime) -> None:
    assert plan.latest_slot(frequency, AT, LIMA, slot - SECOND) == previous
    assert plan.latest_slot(frequency, AT, LIMA, slot) == slot
    assert plan.latest_slot(frequency, AT, LIMA, slot + SECOND) == slot


def test_every_six_hours_across_midnight() -> None:
    assert plan.latest_slot("every_6h", AT, LIMA, lima(3, 4, 2, 59)) == lima(3, 3, 21)
    assert plan.latest_slot("every_6h", time(23, 0), LIMA, lima(3, 4, 4, 59)) == lima(3, 3, 23)


def test_never_has_no_slot() -> None:
    assert plan.latest_slot("never", AT, LIMA, lima(3, 3, 12)) is None
    assert not plan.is_outstanding(None, None, lima(3, 3, 12))
    assert not plan.is_due(None, None, None, lima(3, 3, 12), RETRY)


def test_with_no_good_backup_it_is_due_at_once() -> None:
    assert plan.is_due(lima(3, 3, 3), None, None, lima(3, 3, 12), RETRY)


def test_a_run_missed_for_days_is_due_once() -> None:
    now = lima(3, 5, 12)
    slot = plan.latest_slot("daily", AT, LIMA, now)
    assert plan.is_due(slot, lima(3, 2, 3), lima(3, 2, 3), now, RETRY)
    assert not plan.is_due(slot, now, now, now + timedelta(hours=1), RETRY)


@pytest.mark.parametrize(("minutes", "due"), [(29, False), (30, True)])
def test_a_failed_try_is_tried_again_after_the_wait(minutes: int, due: bool) -> None:
    tried = lima(3, 3, 3)
    assert plan.is_due(lima(3, 3, 3), None, tried, tried + timedelta(minutes=minutes), RETRY) is due


def test_a_clock_that_went_back() -> None:
    now = lima(3, 3, 12)
    ahead = lima(3, 9, 12)
    assert plan.is_due(lima(3, 3, 3), None, ahead, now, RETRY)
    assert plan.is_due(lima(3, 3, 3), ahead, None, now, RETRY)
    assert plan.is_outstanding(lima(3, 3, 3), ahead, now)


NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def aged(days: int, hours: int = 0) -> str:
    return plan.name_for(NOW - timedelta(days=days, hours=hours))


def test_a_name_says_its_instant_in_utc() -> None:
    name = plan.name_for(datetime(2026, 12, 25, 3, 0, tzinfo=LIMA))
    assert name == "brain-20261225T080000Z.dump.age"
    assert plan.instant_of(name) == datetime(2026, 12, 25, 8, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "name",
    ["notes.txt", "brain-20261225T080000Z.dump.age.part", "brain-20261325T080000Z.dump.age", "brain-.dump.age"],
)
def test_other_names_are_never_removed(name: str) -> None:
    assert plan.instant_of(name) is None
    assert plan.to_remove([name, aged(400), aged(500)], NOW, 7, 90) == {aged(500)}


def test_which_copies_stay() -> None:
    kept = [aged(1), aged(1, 1), aged(6), aged(6, 1), aged(8), aged(30), aged(89)]
    removed = [aged(8, 1), aged(91), aged(400)]
    assert plan.to_remove(kept + removed, NOW, 7, 90) == set(removed)


def test_the_newest_copy_stays_however_old() -> None:
    assert plan.to_remove([aged(400)], NOW, 7, 90) == set()


@pytest.mark.parametrize(
    ("key", "default", "bad"),
    [("backup_frequency", "daily", "hourly"), ("backup_time", time(3, 0), "03:00")],
)
def test_the_two_settings(key: str, default: object, bad: object) -> None:
    [setting] = [each for each in settings.registry.settings() if each.key == key]
    assert (setting.default, setting.module) == (default, "operations")
    with pytest.raises(ValueError):
        settings.registry.set_value_in(None, None, key, bad, NOW)
