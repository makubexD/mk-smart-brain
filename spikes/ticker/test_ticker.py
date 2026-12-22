import os
import random
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import psycopg
import pytest

DSN = os.environ["SPIKE_DSN"]
HERE = Path(__file__).parent


@pytest.fixture(scope="session", autouse=True)
def schema():
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        conn.execute((HERE / "schema.sql").read_text())


@pytest.fixture
def db():
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("TRUNCATE follow_up_policy, follow_up_attempt, notification")
        yield conn


def seed(db, count, overdue_seconds=60, interval=86400):
    db.execute(
        "INSERT INTO follow_up_policy (user_id, next_fire_at, interval_seconds)"
        " SELECT gen_random_uuid(), now() - make_interval(secs => %s), %s"
        " FROM generate_series(1, %s)",
        (overdue_seconds, interval, count),
    )


def scalar(db, sql):
    return db.execute(sql).fetchone()[0]


def counts(db):
    return (
        scalar(db, "SELECT count(*) FROM follow_up_attempt"),
        scalar(db, "SELECT count(*) FROM notification"),
    )


def wait_until(condition, what):
    deadline = time.monotonic() + 20
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.005)


def backends(db, extra="true"):
    return scalar(db, f"SELECT count(*) FROM pg_stat_activity WHERE application_name = 'ticker' AND {extra}")


def wait_no_ticker(db):
    wait_until(lambda: backends(db) == 0, "the killed ticker's session to end")


def start(*args, **env):
    return subprocess.Popen(
        [sys.executable, "ticker.py", *args],
        cwd=HERE, env={**os.environ, **env}, stdout=subprocess.PIPE, text=True,
    )


def run(*args, expect=0, **env):
    process = start(*args, **env)
    out, _ = process.communicate(timeout=120)
    assert process.returncode == expect
    return int(out) if expect == 0 else None


def assert_all_fired_once(db, count):
    assert counts(db) == (count, count)
    assert scalar(db, "SELECT count(DISTINCT policy_id) FROM follow_up_attempt") == count
    assert scalar(db, "SELECT count(*) FROM follow_up_policy WHERE attempt_count <> 1 OR revision <> 1") == 0
    assert scalar(db, "SELECT count(*) FROM follow_up_policy WHERE next_fire_at <= now()") == 0


def test_one_run_then_nothing_new(db):  # cases 1, 2
    seed(db, 100)
    assert run("tick") == 100
    assert_all_fired_once(db, 100)
    assert run("tick") == 0
    assert_all_fired_once(db, 100)


def test_kill_before_commit(db):  # case 3
    seed(db, 100)
    run("tick", expect=-9, CRASH_POINT="after_attempts")
    wait_no_ticker(db)
    assert counts(db) == (0, 0)
    run("tick")
    assert_all_fired_once(db, 100)


def test_kill_after_first_commit(db):  # case 4
    seed(db, 100)
    run("tick", "--batch-size", "10", expect=-9, CRASH_POINT="after_commit")
    wait_no_ticker(db)
    assert counts(db) == (10, 10)
    assert run("tick", "--batch-size", "10") == 90
    assert_all_fired_once(db, 100)


def test_two_tickers(db):  # case 5
    seed(db, 100)
    slow = start("tick", "--batch-size", "10", BATCH_DELAY_MS="3000")
    wait_until(
        lambda: backends(db, "state = 'idle in transaction' AND query LIKE 'INSERT INTO notification%%'"),
        "the slow ticker to hold a batch",
    )
    fast = run("tick", "--batch-size", "10")
    assert slow.poll() is None, "the fast ticker waited for the slow one"
    assert counts(db) == (fast, fast)
    out, _ = slow.communicate(timeout=60)
    assert slow.returncode == 0
    assert fast > 0 and int(out) > 0
    assert_all_fired_once(db, 100)


def test_overdue_policy_fires_once_and_keeps_its_grid(db):  # case 6
    interval = 86400
    seed(db, 1, overdue_seconds=5 * interval + 60, interval=interval)
    before = scalar(db, "SELECT next_fire_at FROM follow_up_policy")
    run("tick")
    assert counts(db) == (1, 1)
    after = scalar(db, "SELECT next_fire_at FROM follow_up_policy")
    assert (after - before).total_seconds() == 6 * interval
    assert scalar(db, "SELECT next_fire_at > now() FROM follow_up_policy")


def test_random_kills(db):  # case 7
    seed(db, 500)
    mid_run = 0
    for _ in range(20):
        process = start("tick", "--batch-size", "10", BATCH_DELAY_MS="50")
        wait_until(lambda: backends(db), "the ticker to connect")
        time.sleep(random.uniform(0, 0.1))
        process.kill()
        process.communicate(timeout=20)
        assert process.returncode == -9
        wait_no_ticker(db)
        attempts, notifications = counts(db)
        assert attempts == notifications
        mid_run += 0 < attempts < 500
    print(f"\nkills with a partial result: {mid_run}/20, attempts at the last: {attempts}")
    assert mid_run >= 5, "inconclusive: too few kills landed mid-run"
    run("tick", "--batch-size", "10")
    assert_all_fired_once(db, 500)


def test_kill_after_send_repeats_that_send(db, tmp_path):  # case 8
    seed(db, 3)
    run("tick")
    provider = tmp_path / "provider.log"
    run("deliver", expect=-9, CRASH_POINT="after_send", PROVIDER_FILE=str(provider))
    wait_no_ticker(db)
    (first,) = provider.read_text().split()
    assert run("deliver", PROVIDER_FILE=str(provider)) == 3
    sends = Counter(provider.read_text().split())
    assert sends.pop(first) == 2
    assert list(sends.values()) == [1, 1]
    assert scalar(db, "SELECT count(*) FROM notification WHERE status = 'sent'") == 3
