# Plan: R1 phase 4, availability

Phase 4 of `docs/plan-r1.md`. Spec: `docs/spec-availability.md`. Branch: `feat/r1-availability`, from `main`.

Covers V1-V19. No command or button yet (phase 8): this phase is the database, the holiday file, the rules and the
Python operations. Nothing is recomputed on a change: `next_fire_at` arrives in phase 5.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data is invented; no secrets or personal data in any file (the repository is public).
- Logs and error messages carry ids only: never trip names or notes. Those fields are `field(repr=False)`.
- No `now()`, `current_date` or `current_timestamp` in SQL; Python passes the instant in.
- A step is accepted only when the whole suite also passes: `bash scripts/pg.sh uv run pytest -q`.
- The rules (`schedule.py`) are pure: no database, no file, no clock. They work on a `Calendar` and an `ItemRules`
  given to them, so tests invent both, holidays included.
- Every operation is a pair: `name(conn, user_id, ...)` opens `as_user` and calls `name_in(conn, user_id, ...)`. Each
  new `_in` operation is added to `INSIDE` of `tests/test_operations.py`, with a naive instant case there.
- Every write to `week_block`, `day_change` or `trip` goes through one context manager,
  `availability.changing_schedule`: it checks the instant and the user, and takes a per-user advisory lock before
  anything is read. Phase 5 hooks in there. A write to `item_availability` goes through `items.changing`.

## Decisions made in this plan

The spec does not settle these. Change any of them here before `/next`.

| Choice | Value |
|---|---|
| Ends of a block | `[starts, ends)`: at `starts` it has begun, at `ends` it is over |
| Weekdays | ISO, 1 (Monday) to 7 |
| Blocks of one kind | several rows are allowed, but no two share a weekday |
| Lunch outside the work block | allowed; it counts as lunch, on working days only |
| `work` items at lunch | allowed: lunch is part of work |
| A `work` day change on a day with no block | borrows work **and** lunch from the nearest earlier weekday that has work |
| `office` items | never on Saturday, Sunday or a national holiday. Else: working day, the lunch block; day off or a weekday without work, the usual work hours |
| A clock time you gave, inside a trip that pauses the item | the pause wins |
| How a clock time reaches the rules | the caller passes it (`clock_time`) for that one message only; a repeat or nag passes none |
| **An item due inside a trip** | `needs_home` alone never pauses it. Pausing needs a confirmed tap, stored as `confirmed_due`, the due day that was confirmed. A new due day asks again |
| The due day | `last_day`, or the user's day of `at`. Only the `due` role counts |
| `next_free`, `next_wake` | the first start **after** the instant, also when it is free or asleep already. Trip pauses do not move them |
| A clock time the zone skips | moves to the first minute that exists. A repeated time counts both times |
| The same day change or trip added twice | the first is returned, `new` is false |
| Where the holiday file lives | `src/brain/data/holidays/PE.csv`, so it ships with the package (the spec says `data/holidays/PE.csv`) |
| `ticker` and an item's due day | no grant on `item` or `item_date` in this phase; phase 5 adds it with the rest of due work |
| The preset for users that already exist | no backfill: there is no real data yet |

## Step 1: Availability tables `[inline: worker unavailable]`

Files: `src/brain/migrations/0009_availability.sql`, `tests/seed.py`, `tests/test_availability_schema.py`,
`tests/test_items_schema.py`.

Create branch `feat/r1-availability` from `main` first, unless it already exists. The four tables of spec section 2,
each with `(user_id, id)` as primary key, forced row security and the policy of `0003_items.sql`.

| Table | Constraints | `app` | `ticker` |
|---|---|---|---|
| `week_block` | `kind` one of three; `weekdays smallint[]`, one dimension, not empty, 1-7, no null, no repeat; `starts <> ends`, both not null and with no seconds | select, insert, delete | select |
| `day_change` | `first_day <= last_day`, both not null; `kind` `off` or `work`; `created_at` not null | select, insert, delete | select |
| `trip` | `first_day <= last_day`, both not null | select, insert, update, delete | select |
| `item_availability` | unique `(user_id, item_id)`; key to `item` with `user_id`; `moment` null or one of four; `needs_home` boolean, null allowed; `confirmed_due date` set only when `needs_home` is true | select, insert, update | select |

`seed.py` writes a row in each for both users. `item_availability` adds a key to `item`: check every test that deletes
items (`tests/test_items_schema.py` has one) and every fixture built on the full seed.

Cases: each constraint refuses a bad row; `ticker` reads every user's rows in the four tables and cannot insert,
update or delete them (V19), and still cannot read `item` or `item_date`; the isolation and schema checks pass.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_availability_schema.py tests/test_isolation.py tests/test_items_schema.py`

## Step 2: National holidays `[inline: worker unavailable]`

Files: `src/brain/data/holidays/PE.csv`, `src/brain/holidays.py`, `tests/test_holidays.py`, `docs/spec-availability.md`.

The rows for 2026 and 2027 (`date`, `name` in Spanish) are taken from gob.pe or El Peruano with a web search, **not
from memory**: laws of recent years added holidays and the Easter dates move. The commit message names the sources.
Days the government declares non-working are left out. Fix the path in the spec.

`load(path=PE)` returns `{date: name}` and raises `ValueError` on a bad header, a bad or repeated date or a blank name.
`missing_years(holidays, today)` returns which of this year and the next have no rows.

Cases: V15 with invented rows (only this year, only next year, neither, both); each bad file; the shipped file loads, is
in date order, has rows for 2026 and 2027 (pinned years, not today's), and holds 1 January and 28 July of each.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_holidays.py`

## Step 3: Wall-clock intervals and days `[inline: worker unavailable]`

Files: `src/brain/schedule.py`, `tests/test_schedule_days.py`.

`Block(kind, weekdays, starts, ends)`, `DayChange(kind, first_day, last_day, created_at, id)`,
`Trip(first_day, last_day)` and `Calendar(zone, blocks, day_changes, trips, holidays, lunch_is_personal=False,
urgent_at_lunch=True)`, all frozen. The preset blocks are one constant, `PRESET`, here.

An instant is read as its wall-clock time in `zone`. A block belongs to the day it starts, so a moment is looked up in
the blocks of its day and of the day before. `is_working(day)`: the newest day change covering it (by `created_at`,
then `id`) decides; with none, it has a work block and is not a holiday. `is_asleep(instant)`.

Cases: V2; V10; V11; V5's «a working day»; V7; a Friday 22:00 to Saturday 09:00 sleep is Friday's; a day change on
Saturday moves neither it nor a Friday night shift; a `work` change on a Saturday borrows Friday's hours, on a Monday
with no block the week before; a holiday is not a working day; a `work` change on it is; a naive instant raises.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_schedule_days.py`

## Step 4: Moments `[inline: worker unavailable]`

Files: `src/brain/schedule.py`, `tests/test_schedule_moments.py`.

`ItemRules(moment=None, needs_home=None, due=None, confirmed_due=None)`; `due` is a day.
`Calendar.is_allowed(item, instant, urgent, clock_time=None)` follows the table of spec section 4 and the decisions
above. An empty `moment` is `free`. Sleep wins over every moment, except at `clock_time` itself.

Trip pause: the instant's day is in a trip and `needs_home` is true; an item whose `due` is in that trip is paused only
when `confirmed_due == due`.

Cases: V1, V3 (the «not allowed» half), V4, V5, V6 (not allowed), V8 (10:00 no, 13:00 yes), V9 (07:00 with its clock
time yes, a nag at 07:30 no), V12, V13, V17, V18; `office` on a day off that is a weekday, on a Saturday with a `work`
change and on a holiday; a `work` item at lunch; `any` asleep and awake; a paused item at its clock time.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_schedule_moments.py`

## Step 5: The next instant `[inline: worker unavailable]`

Files: `src/brain/schedule.py`, `tests/test_schedule_next.py`.

`next_allowed(item, instant, urgent, clock_time=None)`, `next_free(instant)` and `next_wake(instant)`; each returns an
aware UTC instant, or None if there is none within 366 days. What is allowed changes only at midnight, at a block's
start or end, or at `clock_time`: try the instant itself, then those in order. No minute-by-minute search.
`next_free` uses the `free` rule with `urgent` false and no trip, and returns where it turns from not free to free.

Cases: V3 (next is Wednesday 09:00), V6 (the Monday after at 09:00), V8 (13:00), V9 (the nag waits until 09:00), V12
(the day after the trip); `next_free` while free gives the next one, at lunch only with `lunch_is_personal`;
`next_wake` asleep gives the end of this sleep and awake the end of the next; an item paused beyond 366 days gives
None, and so do `next_free` and `next_wake` with no blocks; in `America/Santiago`, a block end in the skipped hour
moves to the first minute that exists, and one in the repeated hour is found both times.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_schedule_next.py tests/test_schedule_moments.py`

## Step 6: The week: blocks and preset `[inline: worker unavailable]`

Files: `src/brain/availability.py`, `src/brain/admin.py`, `tests/test_availability_week.py`,
`tests/test_operations.py`, `tests/test_admin.py`.

`availability.py` declares `lunch_is_personal` (`bool`, false) and `urgent_at_lunch` (`bool`, true) in
`settings.registry`, and holds `changing_schedule`. `set_blocks(conn, user_id, at, kind, blocks)` replaces all blocks of
one kind with the `schedule.Block`s given; an empty list removes the kind. It refuses an unknown kind, a block of
another kind, no weekday or one outside 1-7, `starts == ends`, seconds or a time with a zone, two blocks on one weekday,
and sleep that leaves no minute of some day awake (counting the tail of the night before). `seed_week_in` writes
`PRESET` and joins `admin.NEW_USER_SEEDS`.

Cases: the preset after `create_owner`; replace and remove; each refusal writes nothing, also sleep that covers a day
only together with the night before; two `set_blocks` at once leave one whole set.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_availability_week.py tests/test_operations.py tests/test_admin.py`

## Step 7: Days off, work days and trips `[inline: worker unavailable]`

Files: `src/brain/availability.py`, `tests/test_availability_days.py`, `tests/test_operations.py`.

`add_day(conn, user_id, at, kind, first_day, last_day=None, note=None)` and
`add_trip(conn, user_id, at, first_day, last_day, name=None)` return `Added(id, new)`. A day change is the same as
another when days and kind match and it is the newest of those covering any of those days; a trip, when both days match.
`edit_trip(conn, user_id, at, trip_id, first_day, last_day, name=None)` sets every field and raises `NotFound`.
`remove_day` and `remove_trip` return whether there was one. A `datetime` is not a day. Names and notes are cleaned as
in `lists`.

Cases: one day and a range; the double tap; `off`, then `work`, then `off` again over the same day counts the last;
`last_day` before `first_day`, a `datetime` and an unknown kind write nothing; another user's trip or day is not found
and stays; no `repr` holds a name or note.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_availability_days.py tests/test_operations.py`

## Step 8: An item's moment and «needs home» `[inline: worker unavailable]`

Files: `src/brain/availability.py`, `src/brain/errors.py`, `tests/test_availability_items.py`,
`tests/test_operations.py`.

`set_moment(conn, user_id, at, item_id, moment)` (None clears it) and
`set_needs_home(conn, user_id, at, item_id, value, confirm=False)`, each an upsert of the record inside
`items.changing`. `item_rules(conn, user_id, item_id)` returns the `ItemRules`, and `NotFound` for an item the user
cannot see. Setting `value` true when the due day is in a trip that has not ended (by the user's today) raises
`NeedsConfirmation(due)`, a `ValueError`, unless `confirm` is true; confirmed, it stores `confirmed_due`. False or None
clears `confirmed_due`. One field's write never changes the other.

Cases: V16 for both operations; V13 (`needs_home` remembered from an earlier trip, then a trip over the due day: still
not paused; refused without `confirm`, paused with it); a new due day in the trip is not paused; a trip that ended asks
nothing; bad values write nothing.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_availability_items.py tests/test_operations.py`

## Step 9: Show the week and review a trip `[inline: worker unavailable]`

Files: `src/brain/availability.py`, `tests/test_availability_review.py`, `tests/test_operations.py`.

`week(conn, user_id, at)` returns the blocks, the day changes and trips not yet over, the next national holiday from
the user's today, and `missing_years`. `review(conn, user_id, at, trip_id)` returns three lists of
`(item_id, title, due)` over the open items, raising `NotFound` for a trip the user cannot see:

| List | Holds |
|---|---|
| `due_inside` | `due` in the trip and not paused |
| `paused` | `needs_home` true, and either `due` outside the trip or confirmed |
| `continues` | the rest |

Cases: each list; V13; V14; an item added after the trip follows its `needs_home`; done and dropped items are absent;
another user's items are absent; titles are not in `repr`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_availability_review.py tests/test_operations.py`

## Step 10: Loading a calendar `[inline: worker unavailable]`

Files: `src/brain/availability.py`, `tests/test_availability_calendar.py`, `tests/test_operations.py`,
`docs/plan-r1.md`.

`load_calendar(conn, user_id, holidays)` returns the user's `Calendar`: zone, blocks, day changes, trips and the two
settings. The caller loads the holiday file once. It works as `app` and as `ticker`, inside `as_user`, and **every query
filters by `user_id`**, since `ticker` bypasses row security. It logs a warning with the year when the current or next
year has no rows.

Add to the roadmap's notes for phase 5: grant `ticker` the due day and pass `ItemRules` and `clock_time`; recompute in
`changing_schedule`, on `set_moment` and `set_needs_home`, and on the two settings. For phase 9: report
`missing_years` to the owner.

Cases: with two users who differ, each loads only their own, as `app` and as `ticker` (V19); V10 and V11 through
`set_blocks`, `set_timezone` and the loader; a changed setting is seen; the six rows of the spec's shape check, built
with `items.create` and the operations above, answer `is_allowed` as their `moment` says.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_availability_calendar.py tests/test_operations.py`

## At the finish

The owner checks the 2026 and 2027 holiday rows against El Peruano (`docs/plan-r1.md`, «What the owner does»). Name the
file and the source links in the last message.
