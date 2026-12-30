# Plan: R1 real use, phase 2 (no open item gets stuck)

Roadmap: `docs/plan-r1-real-use.md`. Branch: `feat/r1-stuck`. Claude only; trailer `Route: inline:worker unavailable`.
Test first; invented data only (the repository is public). Rules: `docs/spec-follow-up.md`.

## Likely stuck path (found by reading the code, not yet run)

1. «Regar» repeats every day and waits for the one-off «Comprar manguera».
2. «Comprar manguera» is done, so «Regar» reminds.
3. «Regar» is done. `pacing._is_waiting` sees no completion of the awaited item newer than this one, so it waits
   again, for an item that is closed and will never be done again.
4. With no `due`, `pacing.is_silent` is true: `next_fire_at` stays empty for good, and «Regar» is still open.

`follow_up.rhythm_in` has the same rule in SQL, so the screens would also say it still waits. Spec section 6 says «a
repeating item waits again each time», which holds only if the awaited item can be done again.

## Decision for the owner

| #   | Question                                                                                                | Proposed                                                                                |
| --- | ------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| D1  | A repeating item waits for a one-off item, now done. Then?                                              | The wait is over while that item stays done; undoing its done makes the item wait again |
| D2  | An item waits for one that never reminds (held or advance money, no date): both stay silent             | Accept for now; the test allows it                                                      |
| D3  | «1 hora» on a waiting or held item never comes back (spec section 5 says it should; 3 and 6 say silent) | Accept silent; section 5 gets that sentence                                             |

## What «can still remind» means

It is checked on every open item, after every action, from the stored rows. It does not call `pacing.is_silent`, so the
code under test never judges itself.

`next_fire_at` may be empty only when:

| Reason                   | Condition                                                                                                                           |
| ------------------------ | ----------------------------------------------------------------------------------------------------------------------------------- |
| Never-remind money       | money `held` or `advance`, and no date                                                                                              |
| Waiting for an open item | the awaited item is `open`, has no live (not undone) completion newer than the wait and this item's own live one, and no `due` here |

Nothing else counts: not a snooze, a turn, a repeat, ignored reminders or the question of day 8. A calendar with no
allowed instant is also a reason, but cannot happen here: the preset week, no trips, no holidays.

When `next_fire_at` is set, all three hold:

1. It is at most 15 days after the later of the clock and the item's own current date. A past instant is due now.
2. It is not the `scheduled_for` of an attempt already written: `_write` never leaves one there.
3. In a savepoint that is rolled back: with the clock at `max(clock, next_fire_at)`, up to 3 ticker passes queue a message
   for the item. Each further pass moves the clock to the new `next_fire_at`, and a pass that queues none moves it later.
   This is the rule that finds a stuck item.

## How the sequences are generated

Two items of one user, on the real operations, against PostgreSQL. The test clock is Monday 2026-03-02 10:00 Lima.
`X` is the item under test and has a `with` person. `A` is the item it can wait for.

| Action          | Call                                             | Offered when                      |
| --------------- | ------------------------------------------------ | --------------------------------- |
| `done_x`        | `ledger.done_in`                                 | `X` open and not held money       |
| `done_a`        | `ledger.done_in`                                 | `A` open                          |
| `hour_x`        | `follow_up.snooze_in`, «1 hora»                  | `X` open                          |
| `drop_x`        | `ledger.drop_in`                                 | `X` open                          |
| `drop_a`        | `ledger.drop_in`                                 | `A` open                          |
| `undo_drop_x`   | `ledger.undo_drop_in`                            | `X` is dropped                    |
| `undo_drop_a`   | `ledger.undo_drop_in`                            | `A` is dropped                    |
| `snooze_x`      | `follow_up.snooze_in`, «Mañana»                  | `X` open                          |
| `wait_x`        | `follow_up.set_wait_in(X, A)`                    | `X` and `A` open, `X` not waiting |
| `unwait_x`      | `follow_up.set_wait_in(X, None)`                 | `X` has a wait                    |
| `turn_x`        | `follow_up.set_turn_in`, 7 days or None          | `X` open                          |
| `swap_x`        | `follow_up.swap_turn_in`                         | `X` open with turns               |
| `undo_done_x`   | `ledger.undo_done_in`, latest live completion    | `X` has one                       |
| `undo_done_a`   | `ledger.undo_done_in`, latest live completion    | `A` has one                       |
| `undo_snooze_x` | `actions.undo_snooze_in`, the current revision   | `X` is snoozed                    |
| `keep_x`        | `follow_up.keep_in`                              | `X` is at the question            |
| `lost_tick`     | ticker pass, message not delivered               | some `next_fire_at` is set        |
| `tick`          | ticker at the earliest `next_fire_at`, delivered | some `next_fire_at` is set        |

An offered action must succeed and change something: `snooze_in` returning None, `swap_turn_in` returning False or
`done_in` returning None fails the test. The expected refusals are a table in the test, by action and exception type
(plain `ValueError`, or a class of `errors.py`); for those the savepoint is rolled back, the invariant is checked and the
sequence goes on. Anything else fails. For held money `drop_x` passes `balance="keep"`, so drop and undo are tried.

The clock moves 1 hour before each action; `tick` moves it to the earliest `next_fire_at` if that is later.

`X` is one of 6 kinds: dated (`on` tomorrow), undated, `due` in 10 days, a daily `date` repeat, a `done` repeat of
«2 o 3 días», held money with no date. `A` is a one-off dated item or a «Cobrar sueldo» monthly on 3 March: 12 starts.
2 more starts put the undated and the daily-repeat `X` (with the one-off `A`) at the question: ticked and delivered
until the first `ask` of `X` is delivered, with the clock starting there.

The test runs all orders up to `STUCK_DEPTH` actions, **2** by default. Each branch runs in a savepoint and is rolled
back, so a prefix runs once. Deeper orders are too many (about 920 nodes a start at depth 3, 79,000 at depth 5), so
longer sequences are seeded random walks. TLA+ only if the walks are not enough.

## Step 1: A wait on a done one-off item stays over `[inline: worker unavailable]`

Files: `src/brain/pacing.py`, `src/brain/follow_up_store.py`, `src/brain/follow_up.py`, `docs/spec-follow-up.md`,
`tests/test_pacing_dates.py`, `tests/test_follow_up_operations.py`.

Change (D1): `pacing.Facts` gets `awaited_closed: bool = False`, and `_is_waiting` is false when it is true.
`follow_up_store.facts_in` sets it when the awaited item's `state` is `done` (`ticker` may already read `item.state`).
The query of `follow_up.rhythm_in` applies the same rule. Section 6 gets the sentence of D1. No migration: the wait
stays stored, so undoing the done brings it back.

Write the tests first; cases 1, 3 and 5 must fail before the change.

| #   | Case (`X` waits for `A`; `A` done, then `X` done)                      | Expected                                      |
| --- | ---------------------------------------------------------------------- | --------------------------------------------- |
| 1   | pacing: daily repeat `X`, `awaited_closed` true, `awaited_done_at` set | `next_fire` gives the next occurrence         |
| 2   | pacing: the same, `awaited_closed` false                               | None: it waits again                          |
| 3   | database: daily repeat `X`, one-off `A`                                | a next reminder; `rhythm` has no `awaited_id` |
| 4   | database: case 3, then the done of `A` is undone                       | no next reminder; `awaited_id` is `A`         |
| 5   | database: case 3, then a ticker pass at `next_reminder`                | one message queued for `X`                    |
| 6   | database: daily repeat `X`, `A` a monthly repeat                       | no next reminder; `awaited_id` is `A`         |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_pacing_dates.py tests/test_follow_up_*.py tests/test_ticker.py
tests/test_api_waits.py tests/test_delivery_*.py tests/test_view_reminders.py tests/test_view_taps.py`

## Step 2: Every order of the actions, checked `[inline: worker unavailable]`

Files: new `tests/test_follow_up_stuck.py`. No change in `src/`.

One superuser connection. Holidays are off: the `no_holidays` fixture of `tests/test_follow_up_acceptance.py`, and `{}`
for `_tick_user`. Each start is one test; each first action is one outer transaction that is rolled back.
Inside it: `set_config('app.user_id', ...)`, `SET LOCAL ROLE app` for operations, `ticker` for passes, the superuser
to read and to mark messages delivered. `ticker.as_user` is monkeypatched with a nested version, and the pass is
`ticker._tick_user`; its tally must have no failure. A refusal is handled as said above; any other exception fails the test. A failure prints the start,
the actions in order, the item and the broken rule.

| #   | Case                                                           | Expected                                                                    |
| --- | -------------------------------------------------------------- | --------------------------------------------------------------------------- |
| 1   | checker: an open dated item with `next_fire_at` forced empty   | fails                                                                       |
| 2   | checker: `next_fire_at` forced to an already attempted instant | fails                                                                       |
| 3   | checker: held money with no date, empty                        | passes                                                                      |
| 4   | checker: an undated item waiting for an open item, empty       | passes                                                                      |
| 5   | checker: a daily repeat waiting for a done item, empty         | fails                                                                       |
| 6   | each of the 12 fresh starts, all orders up to `STUCK_DEPTH`    | the invariant holds after every action                                      |
| 7   | each of the 2 ignored starts, all orders up to `STUCK_DEPTH`   | the invariant holds after every action                                      |
| 8   | step 1's change reverted by hand (run once, not committed)     | the daily-repeat `X` with the one-off `A` fails on `wait_x, done_a, done_x` |

A failure other than the path above is a finding: stop, and report the shortest sequence to the owner before changing
`src/`.

Measure the file's run time on this machine. Keep depth 2 if it takes 2 minutes or less (CI has 14 minutes to spare and
is slower); else report the time of each start to the owner. Run depth 3 once, in the background.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_follow_up_stuck.py --durations=14`

## Step 3: Seeded random walks, and record the result `[inline: worker unavailable]`

Files: `tests/test_follow_up_stuck.py`, `docs/spec-follow-up.md` (section 9), `docs/plan-r1-real-use.md`.

From each of the 14 starts, random walks of length 8 over the offered actions, the same checker after each. They also use
`skip_once`, `reschedule` and the words «hasta que lo haga» (`never`) and «insísteme» (`escalate`). The seed is printed
on failure. `STUCK_WALKS` sets the number for each start: 5 by default, 200 in one background run. Add row N22 to
section 9: «any order of done, drop, snooze, wait, turn and undo | every open item can still remind». Mark phase 2 done
in the roadmap, with the depth, the walks and the measured time.

| #   | Case                                   | Expected                           |
| --- | -------------------------------------- | ---------------------------------- |
| 1   | 14 starts, 5 walks each                | pass, no broken rule               |
| 2   | the same seed run twice                | the same actions in the same order |
| 3   | 14 starts, `STUCK_WALKS=200`, run once | pass, no broken rule               |

Test: `STUCK_WALKS=200 bash scripts/pg.sh uv run pytest -q tests/test_follow_up_stuck.py --timeout=0`

**Finish:** no stored row needs repair: the live database has no wait (checked 2026-12-30). `bash scripts/check.sh`, review by **Review tiers** in `skills/next/SKILL.md`, then the full suite in the
background, roadmap and memory, push and PR, merge.
