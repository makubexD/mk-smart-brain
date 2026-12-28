"""The week's blocks, the preset and the two settings (spec-availability.md section 2)."""

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as StillWaiting
from datetime import UTC, date, time

import psycopg
import pytest

from brain import availability, settings
from brain.db.session import as_user
from brain.errors import NotFound, Stale
from brain.schedule import PRESET, Block
from conftest import USER_A, USER_B, connect, wait_until_blocked
from seed import AT, SEEDS

EVERY_DAY = (1, 2, 3, 4, 5, 6, 7)


@pytest.fixture
def database(fresh_database):
    """Users A and B, with no blocks."""
    with psycopg.connect(fresh_database) as admin:
        SEEDS["app_user"](admin, USER_A)
        SEEDS["app_user"](admin, USER_B)
    return fresh_database


@pytest.fixture
def conn(database):
    with connect(database, "app") as conn:
        yield conn


def block(kind, weekdays, starts, ends):
    return Block(kind, weekdays, time(*starts), time(*ends))


def stored(database, user_id=USER_A):
    query = "SELECT kind, weekdays, starts, ends FROM week_block WHERE user_id = %s ORDER BY kind, weekdays"
    with psycopg.connect(database) as admin:
        return [Block(row[0], tuple(row[1]), row[2], row[3]) for row in admin.execute(query, [user_id])]


def by_kind(blocks):
    return sorted(blocks, key=lambda block: (block.kind, block.weekdays))


def test_the_week_a_new_user_starts_with(conn, database):
    with as_user(conn, USER_A):
        availability.seed_week_in(conn, USER_A, AT)

    assert stored(database) == by_kind(PRESET)
    assert stored(database, USER_B) == []


def test_blocks_of_one_kind_are_replaced(conn, database):
    with as_user(conn, USER_A):
        availability.seed_week_in(conn, USER_A, AT)
    with as_user(conn, USER_B):
        availability.seed_week_in(conn, USER_B, AT)
    short_friday = [block("work", (4, 3, 2, 1), (9,), (18,)), block("work", (5,), (9,), (15,))]

    availability.set_blocks(conn, USER_A, AT, "work", short_friday)

    kept = [block for block in PRESET if block.kind != "work"]
    assert stored(database) == by_kind([*kept, block("work", (1, 2, 3, 4), (9,), (18,)), short_friday[1]])
    assert stored(database, USER_B) == by_kind(PRESET)


def test_an_empty_list_removes_the_kind(conn, database):
    with as_user(conn, USER_A):
        availability.seed_week_in(conn, USER_A, AT)

    availability.set_blocks(conn, USER_A, AT, "lunch", [])

    assert stored(database) == by_kind(block for block in PRESET if block.kind != "lunch")


def test_blocks_given_one_at_a_time_are_saved(conn: psycopg.Connection, database: str) -> None:
    work = block("work", (1,), (8,), (12,))

    availability.set_blocks(conn, USER_A, AT, "work", iter([work]))

    assert stored(database) == [work]


@pytest.mark.parametrize(
    "kind, blocks",
    [
        ("gym", []),
        ("work", [block("lunch", (1,), (13,), (14,))]),
        ("work", [block("work", (), (9,), (18,))]),
        ("work", [block("work", (0,), (9,), (18,))]),
        ("work", [block("work", (8,), (9,), (18,))]),
        ("work", [block("work", (True,), (9,), (18,))]),
        ("work", [block("work", (1, 1), (9,), (18,))]),
        ("work", [block("work", (1, 2), (9,), (18,)), block("work", (2,), (19,), (20,))]),
        ("work", [block("work", (1,), (9,), (9,))]),
        ("work", [block("work", (1,), (9, 0, 30), (18,))]),
        ("work", [block("work", (1,), (9,), (18, 0, 0, 1))]),
        ("work", [Block("work", (1,), time(9, tzinfo=UTC), time(18))]),
        # Tuesday: asleep until 12:00 by Monday's night, and from 12:00 by its own.
        ("sleep", [block("sleep", (1,), (22,), (12,)), block("sleep", (2,), (12,), (6,))]),
        # Monday: the same, after the night of Sunday.
        ("sleep", [block("sleep", (7,), (22,), (12,)), block("sleep", (1,), (12,), (6,))]),
    ],
)
def test_refused_blocks_write_nothing(conn, database, kind, blocks):
    with as_user(conn, USER_A):
        availability.seed_week_in(conn, USER_A, AT)

    with pytest.raises(ValueError):
        availability.set_blocks(conn, USER_A, AT, kind, blocks)

    assert stored(database) == by_kind(PRESET)


@pytest.mark.parametrize(
    "blocks",
    [
        [block("sleep", (1,), (22,), (12,)), block("sleep", (2,), (12, 1), (6,))],
        [block("sleep", EVERY_DAY, (8,), (7, 59))],
        [block("sleep", EVERY_DAY, (0,), (23, 59))],
    ],
)
def test_sleep_that_leaves_a_minute_awake_is_accepted(conn, database, blocks):
    availability.set_blocks(conn, USER_A, AT, "sleep", blocks)

    assert stored(database) == by_kind(blocks)


def test_two_changes_at_once_leave_one_whole_set(database):
    first = [block("work", (1,), (8,), (12,))]
    second = [block("work", (2,), (9,), (13,))]

    with connect(database, "app") as one, connect(database, "app") as other, ThreadPoolExecutor(1) as pool:
        with as_user(one, USER_A):
            availability.set_blocks_in(one, USER_A, AT, "work", first)
            waiting = pool.submit(availability.set_blocks, other, USER_A, AT, "work", second)
            with pytest.raises(StillWaiting):
                waiting.result(timeout=0.5)
        waiting.result(timeout=10)

    assert stored(database) == second


@pytest.mark.parametrize("key, default", [("lunch_is_personal", False), ("urgent_at_lunch", True)])
def test_the_settings_and_their_defaults(conn, key, default):
    assert settings.registry.get(conn, USER_A, key) is default

    settings.registry.set_value(conn, USER_A, key, not default, AT)

    assert settings.registry.get(conn, USER_A, key) is not default


# `AT` is midnight UTC, so the user's day, in Lima, is the one before.
TODAY, YESTERDAY = date(2025, 12, 31), date(2025, 12, 30)


def test_days_that_end_today_are_to_come(conn):
    with as_user(conn, USER_A):
        availability.require_to_come(conn, USER_A, AT, TODAY)

        with pytest.raises(ValueError):
            availability.require_to_come(conn, USER_A, AT, YESTERDAY)


def test_only_a_trip_not_over_is_coming(conn):
    coming = availability.add_trip(conn, USER_A, AT, YESTERDAY, TODAY).id
    over = availability.add_trip(conn, USER_A, AT, YESTERDAY, YESTERDAY).id

    with as_user(conn, USER_A):
        assert availability.coming_trip_in(conn, USER_A, AT, coming).id == coming
        for missing in (over, USER_B):
            with pytest.raises(NotFound):
                availability.coming_trip_in(conn, USER_A, AT, missing)


def test_only_a_day_change_not_over_is_removed(conn, database):
    coming = availability.add_day(conn, USER_A, AT, "off", TODAY).id
    over = availability.add_day(conn, USER_A, AT, "off", YESTERDAY).id

    with as_user(conn, USER_A):
        availability.remove_coming_day_in(conn, USER_A, AT, coming)
        for missing in (coming, over):
            with pytest.raises(NotFound):
                availability.remove_coming_day_in(conn, USER_A, AT, missing)

    with psycopg.connect(database) as admin:
        assert admin.execute("SELECT id FROM day_change").fetchall() == [(over,)]


def test_the_version_is_of_the_blocks_in_any_order():
    version = availability.week_version(PRESET)

    assert availability.week_version(reversed(PRESET)) == version


@pytest.mark.parametrize(
    "changed",
    [block("lunch", (1, 2), (9,), (18,)), block("work", (1,), (9,), (18,)), block("work", (1, 2), (9,), (17,))],
    ids=["kind", "weekdays", "hour"],
)
def test_the_version_follows_a_change_and_returns_when_it_is_undone(changed):
    before = [block("work", (1, 2), (9,), (18,))]
    version = availability.week_version(before)

    assert availability.week_version([changed]) != version
    assert availability.week_version([block("work", (2, 1), (9,), (18,))]) == version


def test_an_empty_week_and_a_full_one_have_their_own_versions():
    assert availability.week_version(()) != availability.week_version(PRESET)


def test_a_replacement_needs_the_version_of_the_week(conn, database):
    new = [block("work", (1,), (8,), (12,))]
    with as_user(conn, USER_A):
        availability.seed_week_in(conn, USER_A, AT)

        with pytest.raises(Stale):
            availability.replace_blocks_in(conn, USER_A, AT, "work", new, availability.week_version(()))
    assert stored(database) == by_kind(PRESET)

    with as_user(conn, USER_A):
        version = availability.week_version(availability.week_in(conn, USER_A, AT, {}).blocks)
        availability.replace_blocks_in(conn, USER_A, AT, "work", new, version)

    assert stored(database) == by_kind([*(b for b in PRESET if b.kind != "work"), *new])


def test_a_replacement_waits_for_a_change_before_it_reads_the_week(conn, database):
    with as_user(conn, USER_A):
        availability.seed_week_in(conn, USER_A, AT)
    version = availability.week_version(PRESET)
    new = [block("work", (1,), (8,), (12,))]
    with (
        connect(database, "app") as second,
        psycopg.connect(database, autocommit=True) as admin,
        ThreadPoolExecutor() as pool,
    ):
        with as_user(conn, USER_A):
            availability.set_blocks_in(conn, USER_A, AT, "lunch", [])

            def replace():
                with as_user(second, USER_A):
                    availability.replace_blocks_in(second, USER_A, AT, "work", new, version)

            other = pool.submit(replace)
            wait_until_blocked(admin, other)
        with pytest.raises(Stale):
            other.result(timeout=10)

    assert stored(database) == by_kind([b for b in PRESET if b.kind != "lunch"])
