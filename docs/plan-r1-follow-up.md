# Plan: R1 phase 5, follow-up

Phase 5 of `docs/plan-r1.md`. Spec: `docs/spec-follow-up.md`; the tables of `docs/spec-delivery.md` section 2.
Branch: `feat/r1-follow-up`, from `main`.

Covers N1-N21; items B6 (repeating), B7, B17; ledger M16, M23. No command or button yet (phase 8) and nothing is sent
(phase 6): this phase is the database, the pacing rules, the Python operations and the `ticker` process.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data is invented; no secrets or personal data in any file (the repository is public).
- Logs and error messages carry ids only: never titles or names.
- No `now()`, `current_date` or `current_timestamp` in SQL; Python passes the instant in. Only `brain/clock.py` reads
  the time.
- A step is accepted only when the whole suite also passes: `bash scripts/pg.sh uv run pytest -q`.
- `repeats.py` and `pacing.py` are pure: no database, no file, no clock. Tests give them invented values.
- Every operation is a pair: `name(conn, user_id, ...)` opens `as_user` and calls `name_in(conn, user_id, ...)`. Each
  new `_in` operation is added to `INSIDE` of `tests/test_operations.py`, with a naive instant case there.
- Every query of `follow_up_store.py` filters by `user_id`: `ticker` bypasses row security.
- Lock order, always: the schedule's advisory lock, then the user's wait advisory lock, then `item` rows by id, then
  `follow_up` rows by item id. All `follow_up` rows a transaction will write are locked by one ordered query, before
  any of them is updated. `ticker` locks only `follow_up` rows, with `SKIP LOCKED`, and takes no lock on an `item`.
- Every operation is safe to repeat: a repeated tap or update has one effect.

## Modules

| Module | Holds |
|---|---|
| `brain/repeats.py` | pure date maths: series, slots, next occurrence, turns |
| `brain/pacing.py` | pure rules: when an item fires next and with what kind |
| `brain/calendar_store.py` | `load_calendar_in`, `item_rules_in` and their helpers, `lunch_is_personal`, `urgent_at_lunch`. `availability` re-exports them |
| `brain/follow_up_store.py` | reads the facts, locks, writes `next_fire_at`; `recompute_in`. Imports `calendar_store`, `repeats` and `pacing`, and no operation module |
| `brain/follow_up.py` | operations: pace, repeat, turn, wait, snooze, keep, reschedule, skip, next reminder |
| `brain/ticker.py` | one pass over the due rows, the morning check, and the loop |

`items`, `states`, `ledger`, `availability`, `accounts` and `admin` call `follow_up_store` (and `repeats`), never
`follow_up`, so there is no import cycle. The nine settings of spec section 8 are declared in `follow_up_store`.

## Decisions made in this plan

What the specs leave open. Change any of them here before `/next`.

| Choice | Value |
|---|---|
| How `ticker` reads many users | it lists the active users with due rows (no lock), then one `as_user` transaction per user, up to 100 rows each. One user's failure is logged by id and the pass goes on |
| `outbox.item_id` | no foreign key: it would lock the item while `ticker` holds the `follow_up` row, and deadlock with done. The row reaches the item through its attempt |
| Ignored days | read from `outbox.delivered_at`, `turn` and `check` rows excluded, in the user's zone, after `last_response_at`, today not counted |
| The 8th day | the question goes when the days already ignored are at least `ask_after_days` - 1; then again `ask_again_days` after a delivered question |
| A snooze that reaches the limit | snooze returns whether it must ask now (N6); no attempt is written by the snooze itself |
| `next_allowed` finds nothing | `next_fire_at` empty, a warning with the ids; «show when it reminds next» returns none. Phase 8 words it |
| Holidays in a recompute | `follow_up_store` loads the file once and caches it; tests replace it |
| `load_calendar` | reads only day changes and trips that end yesterday or later (the user's day); warns a missing year once per process |
| Current occurrence of a repeat | the date of its repeating role: `due`, else `on`, else `start` |
| Its slot in a `date` repeat | the latest series date not after the item's date |
| Which occurrences are closed | the `occurrence_on` of the live completions. Done and `owed` skip them |
| What done closes, money repeat | the oldest open series date from `slot(item_date)`, else the next open one. A money item takes only a `date` repeat |
| What done closes, any other `date` repeat | `done_on` earlier than today: `slot(done_on)` if not closed. Else the later of `slot(done_on)` and `slot(item_date)`; if that is closed or none has arrived, the next open one |
| The date after done and undo, `date` repeat | done never moves it back; undo sets the earlier of the current date and `occurrence_on` |
| The same, `done` repeat | done sets `done_on` plus the interval, earlier or later, unless a live completion has a later `done_on`. Undoing the latest live completion restores its `occurrence_on`; an older one leaves the date |
| `completion.occurrence_on` | `date` repeat, money included: the slot closed, also when the date was moved; `done` repeat: the item's date before the move |
| All dates of a repeating item | move by the same number of days, except a «2 o 3 días» repeat: `start` and `due` are set from `done_on`; an `at` keeps its wall-clock time in the user's zone |
| A repeat on an item with no date | it gets `on` = today, which is the anchor |
| «Otra fecha» on a repeating item | on a `date` repeat only within [slot, next slot), the slot being the latest arrived one (a bill: its own, as it stays owed); no bound on a `done` repeat. `items.set_date` refuses the repeating role of a repeating item |
| Money repeats | only `owe` and `owed`, and only `occurrence_payment` entries. The item's date is the oldest unpaid occurrence; owed = open series dates from `slot(item_date)` up to today. No new table |
| Which row of the section 3 table wins (**owner: confirm**) | a clock time on `on` or `start`: that instant. A `due` with a clock time: from `due_lead_days` before, as any `due`, and at the instant. Otherwise `start`, then `on`, then `due` |
| What silences a snooze | a closed, `held` or `advance` item, a wait or the other person's turn. A pause earlier than the start of reminding the dates give (section 3) is ignored |
| A repeated snooze tap | `follow_up.snooze_revision`, raised by every snooze and undo; a tap that saw another value does nothing |
| A snooze and a repeat | done and skip on a repeating item clear `paused_until`; a one-off keeps it |
| Kind and next instant | derived again when the row is claimed. The next instant is computed twice, with the new attempt counted as delivered and as not, and the earlier is stored |
| When the morning check may go | within `MORNING_WINDOW` (3 hours) after the end of sleep; with no sleep block, after 09:00 |
| `usual_amount` | not set in this phase: nothing reads it before capture |
| Done on a waiting or turn item | allowed at any time |
| A dropped awaited item | the waits on it are cleared and the operation returns the released item ids |
| Turns | the user's turn is every even block of `turn_days` from `turn_anchor`; «Cambiar turno» moves the anchor by `turn_days` |
| A firing found disallowed | `next_fire_at` moves to the next allowed instant and nothing is written |
| `skipped` | firings of the pace between `scheduled_for` and now, counted up to 1000 |
| A new due instant already used | the attempt's `(follow_up_id, scheduled_for)` exists: nothing is queued and `next_fire_at` moves on |
| `ticker` interval | a pass every 30 seconds |
| Configuration | `ticker` reads `ticker.toml` (only `ticker_dsn`); `config.toml` stays for the admin commands |
| Existing items | no backfill: there is no real data yet. An item with no `follow_up` row is left alone |

## Step 1: Follow-up and outbox tables `[inline: worker unavailable]`

Files: `docs/spec-follow-up.md`, `tests/test_availability_schema.py`, `src/brain/migrations/0010_follow_up.sql`, `tests/seed.py`, `tests/test_follow_up_schema.py`,
`tests/test_isolation.py`.

Create branch `feat/r1-follow-up` from `main` first, unless it already exists. Tables `follow_up`, `follow_up_attempt`,
`daily_check` (spec section 2) and `outbox`, `sent_message` (every column of `spec-delivery.md` section 2), each with
primary key `(user_id, id)`, forced row security and the `per_user` policy. Composite foreign keys, except
`outbox.item_id`. Checks: the value lists of the specs; `pace_every` and `pace_unit` set together, above zero; the same
for `repeat_*`, with `repeat_from` and `repeat_anchor`; `turn_days` with `turn_anchor`; exactly one of
`outbox.attempt_id` and `daily_check_id`, each unique. An item cannot wait for itself.

Grants: `app` reads, inserts and updates the first three, reads and updates `outbox`, reads, inserts and updates
`sent_message`, deletes none. `ticker` as spec section 7: `follow_up` read and update of `next_fire_at`; attempt and
`daily_check` read and insert; `item` columns `id, user_id, state, urgent`; `item_date`, `completion`, `money` read;
`outbox` insert and read. Seed one row per new table.

Cases: the isolation and schema checks pass with the five tables; each check refuses one bad row; `ticker` cannot read
`item.title`, `item.note`, `person` or `sent_message`, cannot insert or update an `item`, cannot update a column of
`follow_up` other than `next_fire_at`, and cannot delete anything (N16, grants).

`follow_up` also has `created_at` (the undated pace counts from it, and `ticker` cannot read `item.created_at`). On
`completion` and `money`, grant `ticker` only the columns the rules use, not `note`. Replace
`test_ticker_still_reads_no_items` with a case that denies `title` and `note`. Add `created_at` to section 2 of
`docs/spec-follow-up.md`, and in section 6 say that the lock that guards a repeat is the item's, not the `money` row.

`follow_up` also has `snooze_revision integer`, 0 at first; add it to section 2 of the spec too.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_follow_up_schema.py tests/test_isolation.py tests/test_availability_schema.py`

## Step 2: Database functions for repeating items `[inline: worker unavailable]`

Files: `src/brain/migrations/0011_follow_up_states.sql`, `src/brain/ledger.py`, `tests/test_ledger_entries_schema.py`, `tests/test_follow_up_states_schema.py`.

Replace in place, same signatures except `record_entry`: `complete_item_unchecked` writes the completion and leaves an item with a
`follow_up.repeat_every` `open`; with a null `occurrence_on` on such an item it stores the date of the repeating role.
`record_entry` allows `occurrence_payment` only on a repeating `owe` or `owed` item, allows no other type there, and completes
that occurrence with the `ledger:` key; its retry returns the first entry. `reverse_entry` of an `occurrence_payment`
undoes its completion, also when the item is `open`. `reopen_item` needs no change unless a test says so.

Cases: B7 two completions, `open`; B6 the same request key twice, one completion; B17 `reopen_item` twice, the second
false; M16 two payments, two entries, two completions, `open`; M23 the `owe` sum of `item_balance` is unchanged; a
reversed payment undoes its completion; `occurrence_payment` on a one-off and `principal` or `adjustment_up` on a repeating item, and a payment on a repeating
`held` item, give
LG009; a one-off item still closes.

Drop and recreate `record_entry` with an `occurrence_on date` argument, grants included; change its callers in
`ledger.py` (passing null until Step 11) and in the schema tests. Also replace `set_money`: on a repeating item it refuses
`held` and `advance`. Case for each.

An `occurrence_payment` changes the balance by 0 in `record_entry`, as in `reverse_entry`, or it raises LG001. The
null-`occurrence_on` fallback turns an `at` date into the user's day with `app_user.timezone`. `set_money` also refuses
a money record on an item with a `done` repeat.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_follow_up_states_schema.py tests/test_ledger_states_schema.py tests/test_ledger_entries_schema.py`

## Step 3: Repeat and turn maths `[inline: worker unavailable]`

Files: `src/brain/repeats.py`, `tests/test_repeats.py`.

A `Repeat(every, unit, up_to, repeat_from, anchor)` with: `occurrence(n)`; `slot(day)`, the latest series date not after
it; `after(day)`, the first later one; `closed_by(item_date, done_on)`, the slot a done closes; `next_date(closed,
done_on)`; `owed(item_date, today)`. `is_users_turn(day, turn_days, anchor)` and `next_turn_start(day, ...)`.

Cases: every 15 days; monthly from 31 January gives 28 February then 31 March; 29 February yearly; daily missed Monday,
done Tuesday, closes Tuesday; the same with `done_on` Monday closes Monday; a date already past the slot takes the next
one; `done` repeat from `done_on`; «2 o 3 días»: start +2, due +3; owed months; weekly turns before and after the
anchor.

`closed_by`, `next_date` and `owed` take the closed dates (decisions table); nothing is read from a database. More
cases: daily missed Monday, done Tuesday, then `done_on` Monday closes Monday; January and February paid, January
reversed, only January is owed and the next payment does not close February again; slot 15 moved to 18 and done on the
16th closes 15.

Case: a 2-day `done` repeat dated the 30th, done on the 22nd, goes to the 24th.

`closed_by(item_date, done_on, today, closed, money)` follows the two «What done closes» rows. `slot` and `owed` are
for `date` repeats only. Case: a bill unpaid in January and February, done in February, closes January.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_repeats.py`

## Step 4: First reminder and pace `[inline: worker unavailable]`

Files: `src/brain/schedule.py`, `src/brain/pacing.py`, `tests/test_pacing_dates.py`.

`Facts` (item state, urgent, dates, `created_at`, money direction, follow-up fields, `schedule.ItemRules`, attempts,
delivered instants) and `next_fire(facts, calendar, settings, now) -> Fire(at, kind, urgent) | None`, `ask` ignored for
now. Spec section 3 (every row), paces in hours and days, turns (one `turn` per turn; a pace or repeat adds reminders in
the user's turns only), waiting (silent until a newer completion of the awaited item, except from `due_lead_days` before
a `due`). A clock time is passed to the rules for the first message only.

Decided in this order: (1) closed, `held` or `advance` with no date, waiting or off-turn give silence; (2) a
`paused_until` with no attempt fired at or after it, and not before the start of reminding the dates give, gives
`next_allowed(paused_until)`, ahead or past, also when the pace is later; (3) else the pace.

Cost: `Calendar.next_allowed` takes about 11 ms per call; make it search the next days first and widen to `SEARCH` only
when they give nothing, with the same answers.

Cases: N1, N2, N3, N11, N12 (pure); each row of the section 3 table; a range starts on its first day; past `due` goes
on; done or dropped gives none; `money` `held`/`advance` with no date gives none; a `due` with a clock time; a `start`
with an `on` at a clock time; «1 hora» on a daily item, also evaluated 20 seconds after `paused_until`; a snooze then a
date moved to later (the date wins); snoozed and waiting; snoozed and off-turn.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_pacing_dates.py tests/test_schedule_next.py`

## Step 5: Ignored reminders `[inline: worker unavailable]`

Files: `src/brain/pacing.py`, `tests/test_pacing_ignored.py`.

Spec section 4: the three `on_ignore` values, the ignored-day count of the decisions table, the question and its weekly
repeat, daily again from `due_lead_days` before a `due` through that day, `escalate` every `escalate_every_hours` from
day `escalate_after_days` with `urgent` true, until the question. `skipped(facts, scheduled_for, now)`, which uses
`is_allowed` only, never a search per firing.

Cases: N4, N5 (no delivery, no question), N19, N20 (also at lunch); `never` over 30 days; an `ask` item slower than daily
keeps its pace; a response starts the count over; days without a message do not count.

For a money repeat the `due_lead_days` window is tested against every unpaid series date and the next one (spec
section 6). Case: one month unpaid and the next month's due day near reminds daily.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_pacing_ignored.py tests/test_pacing_dates.py`

## Step 6: Recompute, and new items `[inline: worker unavailable]`

Files: `tests/test_availability_calendar.py`, `src/brain/calendar_store.py`, `src/brain/follow_up_store.py`, `src/brain/items.py`, `src/brain/availability.py`,
`tests/test_follow_up_recompute.py`.

`recompute_in(conn, user_id, at, item_ids=None)`: locks the rows in id order, builds `Facts`, writes `next_fire_at`.
None means every open item of the user. Declare the nine settings. `items.create_in` inserts the `follow_up` row only
for a new item and recomputes. `items.changing`, after its body, sets `last_response_at` and recomputes; `edit`,
`set_date`, `add_person`, `link`, `set_moment` and `set_needs_home` all pass through it. `load_calendar_in` reads as in
the decisions table.

Cases: a new item has its row and a `next_fire_at`; the same source message twice keeps one row and no response; a date
edit moves it and sets `last_response_at`; `set_moment` moves it; user B's row untouched; works as `app`; past trips are
not loaded and the year warning is logged once.

First move `load_calendar_in`, `item_rules_in`, their helpers and the two lunch settings to `calendar_store`.
`recompute_in` itself adds the items that wait for the given ones, and locks the whole set in one ordered query before
any write. Read only the attempts since `last_response_at` and the latest of each kind. The once-per-process year
warning has a reset that tests use (`test_v15_a_missing_year_is_logged`).

Test: `bash scripts/pg.sh uv run pytest -q tests/test_follow_up_recompute.py tests/test_availability_calendar.py tests/test_items_create.py`

## Step 7: Done, drop and undo `[inline: worker unavailable]`

Files: `src/brain/states.py`, `src/brain/ledger.py`, `src/brain/follow_up_store.py`, `tests/test_follow_up_close.py`, `tests/test_states.py`.

`done_in`, `drop_in`, `undo_done_in`, `undo_drop_in` and the ledger's writes (`record`, `reverse`, `set_money`,
`remove_money`, which can close, reopen or silence an item) recompute the item and every item waiting for it, in the same
transaction. Done and drop set `last_response_at`; a repeated tap changes nothing. `drop_in` clears the waits on the
dropped item and returns the released ids; `states.drop_in`, `ledger.drop_in` and their callers carry them.

Cases: done empties `next_fire_at`, undo restores it; a paid debt stops reminding, a reversal restarts it; N12 end to
end; a dropped awaited item frees the waiter, which is reported; N10 for a one-off.

`states.drop_in` returns None when nothing changed and else a result with `released`; `ledger.Dropped` gets
`released=()`. Change the assertions in `tests/test_states.py` to match.

`states.drop_in` and `ledger.drop_in` take the user's wait lock right after `require_user`, before any item lock;
taking it again in the nested call is harmless. Case: a concurrent wait on an item and `ledger.drop` of it, no deadlock
and no wait left on a dropped item.

Three ledger paths write outside `items.changing` and return before `states.*_in`: `done_in` with `rest`,
`drop_in` with `forgive`, and `undo_done_in` of a `ledger:` completion. Each recomputes (waiters included) and sets
`last_response_at`. Done also resets `snooze_count`. Cases: `ledger.done(rest="paid")` empties `next_fire_at`;
`ledger.undo_done` of it restores it; a forgiving drop that closes empties it and recomputes waiters; done resets the
count.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_follow_up_close.py tests/test_ledger_close.py tests/test_states.py`

## Step 8: Changes of the schedule `[inline: worker unavailable]`

Files: `tests/test_resolver.py`, `tests/test_views.py`, `tests/test_states.py`, `tests/test_availability_calendar.py`, `tests/test_ledger_entries.py`, `tests/test_ledger_close.py`, `tests/test_operations.py`, `src/brain/availability.py`, `src/brain/accounts.py`, `src/brain/follow_up_store.py`,
`tests/test_follow_up_schedule.py`.

`changing_schedule`, after its body, recomputes every open item of the user. `set_timezone_in` takes the instant (change
its callers) and does the same under the schedule lock. Register `settings.registry.on_change` for `lunch_is_personal`,
`urgent_at_lunch` and the follow-up settings. With no items, as when a new user's week is seeded, it does nothing.

Cases: N14 for sleep, a day off, a trip added, edited and removed, the zone; each setting that moves a time; `create-owner`
still works; two changes of one user still take turns.

Split the lock from the recompute: `schedule_lock` takes the advisory lock, `changing_schedule` also recomputes.
`set_needs_home` with a trip uses `schedule_lock` and `items.changing`, so it locks only its own rows.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_follow_up_schedule.py tests/test_admin.py tests/test_settings.py tests/test_resolver.py tests/test_views.py tests/test_states.py tests/test_availability_calendar.py tests/test_ledger_entries.py tests/test_ledger_close.py tests/test_operations.py`

## Step 9: Pace, turn and wait `[inline: worker unavailable]`

Files: `src/brain/follow_up.py`, `tests/test_follow_up_operations.py`, `tests/test_operations.py`.

`set_pace`, `set_on_ignore`, `set_turn` (needs a `with` person), `swap_turn`, `set_wait` (refuses itself and a cycle),
each taking None to clear where it makes sense, through `items.changing`. `next_reminder(user, item)` returns the instant
or none. `recompute` is exposed as an operation.

Cases: each set and cleared; bad values refused; a wait cycle of two and three items refused; another user's item is
`NotFound`; N11 end to end.

`set_wait` takes the user's wait lock and locks both items in id order: only the waiting one goes through
`items.changing` (so only it gets `last_response_at`), the awaited one takes a plain row lock. It refuses an awaited
item that is not `open`. Case: the awaited item's `updated_at` and `last_response_at` do not change. Dropping takes the same lock (Step 7).
`swap_turn` takes the `turn_anchor` the user saw and does nothing if it changed.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_follow_up_operations.py tests/test_operations.py`

## Step 10: Repeats `[inline: worker unavailable]`

Files: `tests/test_operations.py`, `src/brain/follow_up.py`, `src/brain/states.py`, `src/brain/items.py`, `tests/test_follow_up_repeats.py`.

`set_repeat` and clearing it: anchor as in the decisions table. Under the item lock of `items.changing` (`app` cannot
lock `money`) it refuses a live `principal`, a balance above zero, `held` or `advance` money, and a `done` repeat on a
money item.

`states.done_in` computes what is closed before calling `complete_item` (by the money rule when the item has money),
passes it as `occurrence_on` (`done` repeat: the item's date), and moves the dates only when `Done.new`.
`undo_done_in`, only when it changed, moves them as the decisions table says for the kind of repeat. Done and skip clear
`paused_until`.

For a «2 o 3 días» repeat, slack is `repeat_up_to` - `repeat_every`: `set_repeat`, from `on` or `start` D, writes
`start` D and `due` D + slack and removes `on`; from a `due` D it keeps it and writes `start` D - slack. Done sets both
from `done_on`; undo sets `due` to `occurrence_on` and `start` slack before.

`skip_once` moves to the next occurrence with no completion; it takes the occurrence date the user saw and does nothing
if it changed. `reschedule` within its bound. `items.set_date` refuses the repeating role, and adding a role that ranks
above it. «Todos los días» is a daily repeat.

Cases: N7, N8, N10, N13, N21 (the done half), B6, B7, B17; a month-end series over three dones; skip, tapped twice;
reschedule out of bound refused; `set_repeat` on a debt with a balance refused; `set_repeat` of «2 o 3 días» twice
changes nothing; the early `done` repeat undone is back on the 30th; two dones undone oldest first.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_follow_up_repeats.py tests/test_states.py tests/test_items_edit.py tests/test_operations.py`

## Step 11: Bills that repeat `[inline: worker unavailable]`

Files: `tests/test_operations.py`, `src/brain/ledger.py`, `src/brain/follow_up.py`, `tests/test_follow_up_bills.py`.

`ledger.record_in` accepts `occurrence_payment` and, only for a new entry, moves the dates to the next occurrence;
reversing it moves them back. `ledger.done_in` on a repeating item closes the oldest occurrence, through the
money rule of `states.done_in`. `owed(user, item)` lists
the unpaid dates. Nothing skips an unpaid month.

Cases: M16, M23 through `ledger`; N9; the same payment key twice moves the date once; a reversal restores the date; an
undo tap on a ledger completion does both.

`totals` leaves repeating items out (note of `plan-r1-ledger.md`); `open_with` keeps them.

`record_in` computes the slot under the item lock and passes it as `occurrence_on`. A new payment also clears
`paused_until` and resets `snooze_count`. `set_money_in` turns the new refusal into a readable error. Cases: a bill of
the 15th moved to the 18th, paid, then the month before reversed: only that month is owed; a snoozed bill paid early
follows its next date.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_follow_up_bills.py tests/test_ledger_entries.py tests/test_operations.py`

## Step 12: Snooze and the answers to the question `[inline: worker unavailable]`

Files: `src/brain/follow_up.py`, `tests/test_follow_up_snooze.py`, `tests/test_operations.py`.

`snooze(user, item, at, choice, seen_revision, day=None)` with the four choices of spec section 5; `next_free` gives
«Más tarde», hidden when it is not later today (`snooze_choices`). It returns `Snoozed(previous_paused_until,
previous_count, revision, ask)`, `ask` true when the count reaches `snooze_limit` (never for `never`).
`undo_snooze(user, item, at, snoozed)` restores the two values. Both return None and write nothing, `last_response_at`
included, when `snooze_revision` is not the one given: they compare under the item lock before `items.changing`.
`keep` resets the count and is a response. «Otra fecha» of the question is `reschedule`, now also for one-off items
(`due`, else `on`, else `start`), returning the old date.

Cases: each choice; N6; no due date ever moves; undo restores both values; snooze and undo each tapped twice; an edit
between showing the button and the tap still snoozes; keep resets.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_follow_up_snooze.py tests/test_operations.py`

## Step 13: The ticker's pass `[inline: worker unavailable]`

Files: `src/brain/ticker.py`, `src/brain/follow_up_store.py`, `tests/test_ticker.py`.

`tick(conn, clock, holidays)` as `ticker`: spec section 7 and the decisions table. Per user, in one transaction: claim
due rows `FOR UPDATE SKIP LOCKED`, read them again, check open, due and allowed, write the attempt
(`ON CONFLICT DO NOTHING`), the `outbox` row and `next_fire_at`. A recompute never moves a row to an instant already
attempted.

Cases, all connected as `ticker`: N18; N1, N2 and N3 end to end with a `FixedClock`; a week asleep gives one firing with
`skipped`; a done or newly disallowed row writes nothing; two users each get their own rows (N16); a user whose data
fails does not stop the other.

At claim, derive the `Fire` again from the facts now: the kind comes from there, and if its instant is after
now only `next_fire_at` moves. Compute the next instant as in the decisions table. Each item runs in its own
savepoint: one that fails is logged by id and the others go on. More cases: an `ask` delivered after the tick is not
asked again for 7 days; an undelivered one is retried; N20 fires at lunch on day 3 itself; one bad item.

Case: an item snoozed «1 hora», then ticked after it, gets exactly one attempt.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_ticker.py`

## Step 14: The morning check `[inline: worker unavailable]`

Files: `src/brain/follow_up_store.py`, `tests/test_operations.py`, `src/brain/ticker.py`, `src/brain/follow_up.py`, `tests/test_morning_check.py`.

At the end of sleep (`next_wake`), with `morning_check` on: when an item delivered a `reminder` or `ask` yesterday is
still open with no completion dated yesterday, insert the `daily_check` row and one `outbox` row of kind `check`, once a
day. `yesterday_open(user, at)` lists those items for delivery; ticking one is `done` with `done_on` yesterday. Not a
response, no ignored day.

Cases: N17 both halves; N21 the tick closes yesterday and today stays open; setting off; no second check after a restart;
turn messages left out.

It lists active users with a delivery yesterday, whether or not they have due rows, and sends only inside the
window of the decisions table. Cases: no check after the window, so an undo at noon sends none.

The query of what is still open from yesterday lives in `follow_up_store`: it filters by `user_id` and reads no title.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_morning_check.py tests/test_operations.py`

## Step 15: The ticker process `[inline: worker unavailable]`

Files: `src/brain/__main__.py`, `src/brain/ticker.py`, `src/brain/config.py`, `config.example.toml`, `ticker.example.toml`,
`README.md`, `tests/test_ticker_process.py`, `tests/test_config.py`.

`python -m brain ticker` loads `ticker.toml` (same privacy checks), loads holidays once, passes every 30 seconds, survives
a database error by reconnecting, and logs ids and error types only. A `--once` flag for tests. The interval and the batch
size are named constants. Carry over the cases of `spikes/ticker/test_ticker.py`. The spike's crash points are
environment variables inside the ticker; here a test kills the process while its own lock holds it at that point, so
product code gets no test hook.

Cases: N15: two tickers on 100 rows, a kill before commit, a kill after the first commit, each firing once; `ticker.toml`
missing or with a wrong key says which, never the value; the command cannot connect with another role's DSN.

The process uses the real clock, so these tests seed users with no week blocks and items with moment `any`. To
hold the process for a kill, lock `outbox` (before commit) and the second user's `app_user` row (after the first
commit).

Lock `outbox` in `EXCLUSIVE` mode, which lets the ticker read it, and assert the blocked statement is the
`INSERT INTO outbox`. Users are processed in id order; the second hold works through the `user_id` foreign key of
`follow_up_attempt`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_ticker_process.py tests/test_config.py`

## Step 16: Acceptance `[inline: worker unavailable]`

Files: `tests/test_follow_up_acceptance.py`.

One case per N1-N21 that no earlier test runs end to end through operations and `tick` (delivery faked by setting
`delivered_at`), and the roadmap's examples 1, 4, 8, 11, 13, 14, 15 and 16 built with `items.create` and the operations.
Name each test by its id and list in the file header which earlier test covers the rest. A failure is fixed in its
module, in this step.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_follow_up_acceptance.py`

## Step 17: A repeat's clock time on every occurrence `[inline: worker unavailable]`

Owner decision (2026-12-23, option A): for a `date` repeat with a clock time, that time is **the day's message** on each
occurrence, not an extra one. Files: `src/brain/pacing.py`, `tests/test_pacing_dates.py`, `docs/spec-follow-up.md`
(a line in section 6).

The change:

- The clock time moves to the latest arrived open occurrence, else the next. Work out the occurrence from the repeating
  role's date (`due`, else `on`, else `start`), and keep the clock's offset in days from it: the clock may sit on
  another role.
- On the day of an occurrence, the clock replaces the paced message. Days between occurrences keep their paced messages.
- From the day the question is due, the clock message has kind `ask`. After the question there is no clock message
  until `ask_again_days` have passed, except near a due.
- `never` keeps the clock on every occurrence. `escalate`: from day 3 the day's first message is at the clock time,
  then every `escalate_every_hours`; the question as above.
- A one-off item with a clock time does not change.

An earlier try (commit `9a98274`, `_occurrence_clock`, reverted in `498db88`) added the clock beside the paced message,
so an ignored daily item never got the question. Start from it, not as it was.

Cases, preset week, Monday 2 March 2026, every message delivered and none answered, simulated over 18 days:

| Item | Expected |
|---|---|
| daily 07:00 from Tue 3, `ask` | one `reminder` a day at 07:00; `ask` at 07:00 on Tue 10; nothing until the `ask` of Tue 17 at 07:00 |
| daily 20:00 from Tue 3, `ask` | the same at 20:00, never two messages in a day |
| weekly Mon 2 20:00, `ask` | paced messages between Mondays as today; Mon 9 one message only, `ask` at 20:00 |
| daily 07:00, `never` | one `reminder` a day at 07:00 |
| daily 07:00, `escalate` | day 3 starts at 07:00, then every 3 hours; `ask` at 07:00 on day 8 |
| monthly bill, `start` 1st 09:00, `due` 15th, March paid | next message 1 April 09:00 |
| weekly `on` Mon 20:00, `due` Wed | no 20:00 message on the Wednesday |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_pacing_dates.py tests/test_pacing_ignored.py`, then the whole
suite.

**Finish after this step:** the whole feature was already reviewed (full tier) and re-reviewed. Review only this step's
diff, one `py-code-reviewer` at Opus medium. Then the full suite, the roadmap mark, the PR (`Review: full`) and the
merge. Still open, all Low: the `outbox_delivered` index does not lead with `delivered_at`; `keep` and `reschedule`
clear a snooze without bumping `snooze_revision`; `_current_slot` ignores closed occurrences. List them in the PR body.
