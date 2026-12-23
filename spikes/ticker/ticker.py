"""Fire due follow-up policies (`tick`) and send their notifications (`deliver`).

Env: SPIKE_DSN, PROVIDER_FILE (deliver), CRASH_POINT, BATCH_DELAY_MS.
"""
import argparse
import os
import signal
import time

import psycopg


def crash_point(name):
    if os.environ.get("CRASH_POINT") == name:
        os.kill(os.getpid(), signal.SIGKILL)


def tick_batch(conn, batch_size):
    """Fire one batch in one transaction; return the number of policies taken."""
    delay = int(os.environ.get("BATCH_DELAY_MS", "0")) / 1000
    with conn.transaction():
        due = conn.execute(
            "SELECT id, next_fire_at FROM follow_up_policy"
            " WHERE status = 'active' AND next_fire_at <= now()"
            " ORDER BY next_fire_at LIMIT %s FOR UPDATE SKIP LOCKED",
            (batch_size,),
        ).fetchall()
        fired = []
        for policy_id, scheduled_for in due:
            attempt = conn.execute(
                "INSERT INTO follow_up_attempt (policy_id, scheduled_for) VALUES (%s, %s)"
                " ON CONFLICT DO NOTHING RETURNING id",
                (policy_id, scheduled_for),
            ).fetchone()
            if attempt:
                conn.execute("INSERT INTO notification (attempt_id) VALUES (%s)", attempt)
            fired.append((1 if attempt else 0, policy_id))
        if due:
            time.sleep(delay)
            crash_point("after_attempts")
        for counted, policy_id in fired:
            # first scheduled_for + n * interval after now: skipped occurrences do not fire
            conn.execute(
                "UPDATE follow_up_policy SET"
                " next_fire_at = next_fire_at + make_interval(secs => interval_seconds *"
                "   (floor(extract(epoch FROM now() - next_fire_at) / interval_seconds) + 1)),"
                " attempt_count = attempt_count + %s, revision = revision + 1"
                " WHERE id = %s",
                (counted, policy_id),
            )
    return len(due)


def tick(conn, batch_size):
    total = 0
    while taken := tick_batch(conn, batch_size):
        total += taken
        crash_point("after_commit")
    return total


def deliver(conn):
    """One transaction per notification, so a crash repeats at most one send."""
    total = 0
    with open(os.environ["PROVIDER_FILE"], "a") as provider:
        while True:
            with conn.transaction():
                row = conn.execute(
                    "SELECT id FROM notification WHERE status = 'pending'"
                    " LIMIT 1 FOR UPDATE SKIP LOCKED"
                ).fetchone()
                if not row:
                    return total
                provider.write(f"{row[0]}\n")
                provider.flush()
                crash_point("after_send")
                conn.execute("UPDATE notification SET status = 'sent' WHERE id = %s", row)
            total += 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["tick", "deliver"])
    parser.add_argument("--batch-size", type=int, default=100)
    args = parser.parse_args()
    with psycopg.connect(os.environ["SPIKE_DSN"], autocommit=True, application_name="ticker") as db:
        print(tick(db, args.batch_size) if args.command == "tick" else deliver(db))
