# Plan: R1 phase 6, delivery

Phase 6 of `docs/plan-r1.md`. Spec: `docs/spec-delivery.md`. Branch: `feat/r1-delivery`, from `main`.

Covers E1-E19 against a fake channel. No Telegram, no button or Spanish bot wording (phase 8): this phase is the
database, the message structure, the sender and the two operations on failed messages.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data is invented; no secrets or personal data in any file (the repository is public).
- Logs and error messages carry ids and codes only: never titles, names, phones or provider text.
- No `now()`, `current_date` or `current_timestamp` in SQL; Python passes the instant in. Only `brain/clock.py` reads
  the time.
- A step runs its own tests only. The whole suite runs once, at the finish.
- New tests use the shared `database` fixture with their own user ids where they can, as CI has a time limit.
- Every operation is a pair: `name(conn, user_id, ...)` opens `as_user` and calls `name_in(conn, user_id, ...)`. Each
  new `_in` operation is added to `INSIDE` of `tests/test_operations.py`, with a naive instant case there.
- Lock order, after the phase 5 rule: `outbox` rows come last, the pending ones before the sent ones, each set by id.
  The sender locks `outbox` rows and never an `item` or a `follow_up` row.
- No new role and no new grant.

## Modules

| Module | Holds |
|---|---|
| `brain/outbox_store.py` | what another module's transaction does to the outbox: void pending rows, mark a sent message for editing. Imports no other `brain` module but `clock` and `db` |
| `brain/channel.py` | the channel interface, its six answers and the message structure. No database, no words |
| `brain/contact_links.py` | pure: phone and username to link |
| `brain/messages.py` | the settings; reads a user's rows and items and builds the message structure |
| `brain/delivery.py` | the checks before a send, sending, editing, list and retry |
| `brain/sender.py` | the pass over the users and the loop |

`follow_up_store`, `states` and `follow_up` call `outbox_store`, never `delivery`, so there is no import cycle.

## Decisions made in this plan

What the specs leave open. Change any of them here before `/next`.

| Choice | Value |
|---|---|
| Who edits a message after a tap | the tap's transaction only sets `outbox.stale_at` (new column); the sender edits after that commit. So bot and API need no channel. Up to one poll (10 s) late; phase 8 may run the edit at once |
| S1 and voiding | the same mark and the same edit |
| Which row is marked | the item's latest `sent` row only; earlier messages already point down |
| Line state at edit time | derived, not stored: `below` (a later message has the item), `dropped`, `done`, `skipped`, `snoozed`, else `live`. `done` and `skipped`: a live completion or `skipped_at` at or after the attempt's `fired_at` |
| `delivered_at` | the instant read once at the start of the sending transaction, before the send, so a tap during the send counts as after it |
| One message, one transaction | a user's messages are committed one by one, so a crash repeats at most one (E10) |
| Two workers | a non-waiting advisory lock per user for each message and each edit (E11) |
| A tap during a send | it waits on the row locks until the commit, up to the send timeout (E4) |
| Late | the oldest `scheduled_for` of the line is more than `late_after_minutes` before the send (an edit uses `delivered_at`, not now); that oldest time is shown |
| The count in the late notice | the rows of the line plus the `skipped` of each |
| Merged rows | get `delivered_at` and `message_id`, as sent ones |
| Rows of one item | when one is due, all its pending rows go in the same line, also those still backing off |
| Which rows are checked for the instant | the winning row of every line: a `wait`, a block or a bad token delays a row without raising `tries` |
| A clock-time row | `scheduled_for` has the local wall-clock time of an `at` date of the item. Exempt from the instant check while not late; a one-off is also exempt from the turn void, as `ticker` queues it off turn (`spec-follow-up.md` section 7, against `spec-delivery.md` section 3) |
| The morning check's instant | only sleep holds it |
| A morning check after its day | void: its ticks are dated yesterday |
| Skip, a wait, the other person's turn | void the row, as done, snooze and drop do |
| Undo of a snooze | the voided message does not come back; the next firing reminds |
| `wait` | every pending row of the user gets `next_try_at`, and the sender holds that user until then, for rows queued meanwhile |
| `transient` | ends that user's messages in this pass |
| `misconfigured` | rows and marks untouched but `error_code`; ends the whole pass. The alert itself is phase 9 |
| Messages and edits | messages first. A failed edit ends only that user's edits of the pass; after `EDIT_GIVE_UP` (24 h) the mark is cleared and logged |
| Text length | the channel answers `fits(message)`; a group that does not fit is cut shorter |
| Words | phase 8 words the structure. Only the contact texts below are written now, as they are part of a link |
| The `sender` command | the loop and `sender.toml` are built now; `python -m brain sender` comes in phase 8 with the Telegram channel, as there is no channel to run it with |
| Server settings | in `sender.toml`, beside `ticker_dsn` and `app_dsn` |

Contact texts (`src/brain/text/es.toml`, **owner: check the wording**):

| Person role | Text |
|---|---|
| `counterparty` | `Hola, te escribo por: {title}` |
| `from` | `Hola, ¿alguna novedad sobre «{title}»?` |
| `for` | `Hola, ¿cómo estás?` |
| `with` | `Hola, sobre «{title}»: ¿cuándo te viene bien?` |

## Step 1: Faster test databases `[inline: worker unavailable]`

Files: `tests/conftest.py`.

Create branch `feat/r1-delivery` from `main` first, unless it already exists. CI takes about 11.5 of its 20 minutes.
Run `bash scripts/pg.sh uv run pytest -q --durations=25` once. `fresh_database` and `seeded_database` clone a database
that is migrated once per run (`CREATE DATABASE ... TEMPLATE`; a template of its own, never the shared `database`,
which has open connections); database-level privileges, which a clone does not
copy, are applied again with `prepare_database`. `bare_database` and `empty_database` stay as they are.

Cases: the same tests pass, none changed or skipped; `app` cannot create a temporary table in a cloned database; the
run time before and after goes in the commit message. If the clone is not the cost, fix what `--durations` shows in
this file, or say so and leave it.

Test: `bash scripts/pg.sh uv run pytest -q`

## Step 2: Outbox column and store `[inline: worker unavailable]`

Files: `src/brain/migrations/0013_delivery.sql`, `src/brain/outbox_store.py`, `tests/test_outbox_store.py`.

Migration: `outbox.stale_at timestamptz`; partial indexes for pending rows and for stale rows; an index on
`(user_id, item_id)`. No grant. `outbox_store`: `void_pending(conn, user_id, item_ids)` locks those items' pending rows
in one query ordered by id and sets them `void`; `mark_stale(conn, user_id, item_ids, at)` locks, ordered by id, the
latest `sent` row of each item and sets `stale_at`, in a statement of its own, so it sees a send that just committed.
Both call `require_user` and filter by `user_id`.

Cases: voiding sets only pending rows of those items and that user; a second call changes nothing; `mark_stale` marks
one row per item, the latest; none for an item with no sent row; `ticker` still cannot update `outbox` (E14, part).

Test: `bash scripts/pg.sh uv run pytest -q tests/test_outbox_store.py tests/test_follow_up_schema.py tests/test_isolation.py tests/test_migrate.py`

## Step 3: Void and mark on every change `[inline: worker unavailable]`

Files: `src/brain/follow_up_store.py`, `src/brain/follow_up.py`, `src/brain/states.py`, `src/brain/ledger.py`,
`tests/test_delivery_voiding.py`.

Always void then mark, and only for the items named in the call. Never from `_write` or `recompute_in`: they also write
unchanged and waiting items, and a settings change would mark every snoozed message.

- At the end of `respond_in` and `release_in`, after `_write`: for the passed items that are not open or have
  `paused_until` ahead of `at` (drop, snooze, forgive, a payment that closes).
- In `complete_in` (every done, repeats and bill payments included) and `skip_once_in`: always.
- `mark_stale` alone, after the follow-up rows are locked: `states._reopen`, `follow_up.undo_snooze_in`,
  `ledger.undo_done_in` on its reversal path, `ledger.reverse_in` when it reopened or undid a payment, and
  `ledger.record_in` when it reopened (a new `principal` on a paid item). Not inside `_reverse`: it runs before those
  rows are locked, and also for a currency fix, which marks nothing.

Cases, each leaving the pending row `void` and the sent row marked: `states.done` on a one-off; on a repeating item
(stays open); `ledger.done` with the rest paid; `ledger.record` of the settling payment; `ledger.record` of an
`occurrence_payment`; `states.drop`; `ledger.drop` with forgive; `snooze`; `skip_once`. Each undo (done, drop, snooze,
reversed entry) and a reopening `principal` mark the sent row and void nothing. An edit of the title of an open item
does neither. A settings change with two snoozed items marks nothing; done on an item leaves a snoozed waiter unmarked.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_delivery_voiding.py tests/test_follow_up_close.py tests/test_follow_up_snooze.py tests/test_follow_up_repeats.py tests/test_ledger_close.py tests/test_ledger_entries.py tests/test_states.py`

## Step 4: Channel interface and fake `[inline: worker unavailable]`

Files: `src/brain/channel.py`, `tests/fake_channel.py`, `tests/test_channel.py`.

Frozen dataclasses. `Message(kind, lines, snooze_all)`; `Line(item_id, outbox_id, kind, title, state, late_since,
count, owed, links)` (`owed`: the unpaid dates of a repeating bill, else empty), `state` one of `live`, `below`,
`done`, `dropped`, `skipped`, `snoozed`; `Link(kind, url)`. Answers: `Sent(provider_message_id)`, `Wait(retry_after)`,
`Transient(code)`, `Misconfigured(code)`, `Blocked()`, `Rejected(code)`. `Channel` protocol: `name`,
`can_send(user_id)`, `fits(message)`, `send(user_id, message)`, `edit(user_id, provider_message_id, message)`. The
fake records each call, takes a queue of answers, can reject a given item, can set a length limit, can run a callback
during a send, and can raise a `BaseException` after recording.

Cases: the fake answers in the queued order, then `Sent` with a new id; each switch above does what it says.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_channel.py`

## Step 5: Contact links and texts `[inline: worker unavailable]`

Files: `src/brain/contact_links.py`, `src/brain/text/es.toml`, `src/brain/texts.py`, `tests/test_contact_links.py`.

Spec section 5. A phone: spaces, dots, dashes and brackets removed; a leading `+` or `00` means the rest is the full
number; else the digits are full only if they start with `default_country_code` and are more than 9, and get the code
otherwise. Anything else left, or fewer than 8 or more than 15 digits in the end, is no phone. A username: a leading
`@` removed, then 5 to 32 of `A-Za-z0-9_`, else none. The text is percent-encoded. The four texts are declared by
`contact_links`, with `brain.contact_links` in `texts.MODULES`. `for` has no placeholder.

Cases (E13): `987 654 321` with code `51` gives `https://wa.me/51987654321?text=…`; `+34 600-000-000` and
`0034600000000` give `34600000000`; `12ab`, `123` and 16 digits give no phone; `@ana_perez` gives
`https://t.me/ana_perez?text=…`; `a b` gives none; phone only, username only, both, and neither
(`https://wa.me/?text=`); an empty text for a private item gives `text=`; `#`, `&`, `?` and a line break in a title
are encoded; `texts.check` is clean.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_contact_links.py tests/test_texts.py`

## Step 6: Build a message from rows `[inline: worker unavailable]`

Files: `src/brain/messages.py`, `tests/test_messages.py`.

Declare in `messages`, which reads them, `late_after_minutes` (15, max 10080), `group_max_items` (8, max 20),
`line_max_chars` (200, 20 to 1000) and `default_country_code` (`"51"`, 1 to 3 digits), module `delivery`.
`messages.new_line(conn, user_id, rows, now)` builds the line of one item from its rows.
`messages.of_sent(conn, user_id, message_id, now)` (owed dates from `Repeat.owed` and `closed_of`, never
`follow_up.owed_in`, which locks the item) rebuilds a sent message from its `sent` and `merged` rows: lateness
from `delivered_at`, state as in «Decisions». Titles are cut at `line_max_chars`, ending
`…`. Links come for each linked person, only when a person is linked. A check message's lines are
`follow_up_store.yesterday_open_in` for the day before its own.

Cases: a line on time has no `late_since`, also when rebuilt an hour later; 16 minutes late, it has the oldest time and
the count of rows plus `skipped`; a turn row gives a `turn` line; a repeating bill lists its unpaid dates; the title is
the current one, cut; a private item's links have no text; each of the six states, `done` and `skipped` on a repeating
item too, a completion between `fired_at` and `delivered_at` included; `live` again after each undo; «snooze all» is set
for a message of two or more lines with one live, and unset when none is.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_messages.py tests/test_settings.py`

## Step 7: What may be sent now `[inline: worker unavailable]`

Files: `src/brain/delivery.py`, `src/brain/pacing.py`, `tests/test_delivery_due.py`, `tests/test_operations.py`.

`next_group_in(conn, user_id, at, calendar)`: finds the items with a due pending row (`next_try_at` empty or past) and
the due checks, locks **all** pending rows of those with `FOR UPDATE SKIP LOCKED`, ordered by id, applies spec section 3
steps 3 to 5 and the «Decisions», writes `void` and `next_try_at` where they apply, and returns the rows of the next
message or nothing. An item with a row locked elsewhere is left for the next pass. Rows of one item are one line: the
winner is by kind (`ask`, `reminder`, `turn`), then newest; the others are merged at send. Reminders and turns group,
oldest first, up to `group_max_items`; each `ask` and `check` is alone.

- Silence: `pacing.is_silent`, plus a wait whose `due` is more than `due_lead_days` away. The turn rule and the test of
  an escalating item (urgent) become public functions of `pacing`: no rule is written twice.
- The instant: `calendar.is_allowed` with the item's rules, and `urgent` also when escalating. A check is held only by
  sleep (`next_wake`). If `next_allowed` gives nothing, `next_try_at` = `at` + 30 minutes, the retry cap's default.

Cases: E3; E12; E15 (keep, and an edit, after a queued `ask`); E6 (a retried row at night gets `next_try_at` =
`next_allowed`; a clock time not late goes); an off-turn one-off clock time goes, an off-turn pace row is void; a row
delayed by a 429 from 21:55 past 22:00 is held to `next_allowed`; a check retried at 09:01 on a working day goes, and
one queued at 10:00; an escalated retry at lunch follows `urgent_at_lunch`; void for dropped, snoozed, waiting and a
check of yesterday's day; E2's cut; a backed-off row plus a new row of the same item give one line with count 2; an
item with only future `next_try_at` is left; a row locked by another connection is skipped.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_delivery_due.py tests/test_pacing_dates.py tests/test_pacing_ignored.py tests/test_operations.py`

## Step 8: Send a message `[inline: worker unavailable]`

Files: `src/brain/delivery.py`, `tests/test_delivery_send.py`.

`send_next(conn, user_id, clock, channel, holidays)`, one transaction: skip a disabled user, a blocked identity or
`can_send` false; take the advisory lock or return; get the group; cut it until `channel.fits`; send; on `Sent` insert
`sent_message`, set the winners `sent` and the rest `merged`, both with `delivered_at` and `message_id`, and call
`mark_stale` for the items **before** the new rows change, so the earlier message is the one marked (S1). `now` is read
once, before the send, and is `delivered_at`. Morning checks mark
nothing. Returns what happened, so the caller knows whether to go on. An answer other than `Sent` rolls back for now.

Cases: E1 (three due, one message, three `delivered_at`); E2 (two messages, none lost); E5 (one late line with the count
3); E10 (the fake raises after send: rows still pending, the next call sends it once more); E11 (two connections, the
second call made during the first's send: each row sent once); E17 (only the old line of the item sent again is marked);
E19 (a check is never marked); a disabled user and a blocked identity send nothing and keep their rows.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_delivery_send.py`

## Step 9: Failed sends `[inline: worker unavailable]`

Files: `src/brain/delivery.py`, `tests/test_delivery_failures.py`.

Spec section 4's table. `send_next` takes `retry_first` and `retry_cap`. `Wait`: `next_try_at` = now + `retry_after`
on every pending row of the user, and the result carries that instant. `Transient`, also any `Exception` from `send`:
`tries` + 1, delay `retry_first` doubled per try up to `retry_cap`, no limit of tries (cap the exponent).
`Misconfigured`: `error_code` only. `Blocked`: set `blocked_at` of that channel's identity. `Rejected` on a group:
commit nothing and return the outbox ids of each line; `send_single(conn, user_id, clock, channel, holidays,
outbox_ids)` then sends one line in its own transaction, with everything `send_next` does: the user checks, the
advisory lock, locking the rows still `pending` and the step 7 checks, as the locks of the group are gone. The caller
sends them one by one, spaced, goes on when nothing is left of a line, and stops at any answer other than `Sent` or
`Rejected`. On a single line the winner is `failed` with `error_code`, its merged rows `void`. No item or follow-up
row is written.

Cases: E7 (429, 5xx, success: waits, backs off, one message); E9 (all failing: rows stay pending, `item` and
`follow_up` unchanged); E8 (blocked: nothing while blocked; `blocked_at` cleared by the test, then one line per item);
E16; after a `Wait`, the rows of a second group are held too; a `Wait` midway through single lines stops them; an item
done before its single send is not sent, the others are; a rejected `ask` and a rejected check; the logs of each hold
no title.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_delivery_failures.py`

## Step 10: Edit marked messages `[inline: worker unavailable]`

Files: `src/brain/delivery.py`, `tests/test_delivery_edits.py`.

`edit_next(conn, user_id, clock, channel)`, one transaction: take the same advisory lock as `send_next`, lock the marked
rows of one message by id, rebuild it with `messages.of_sent`, call `channel.edit`, clear `stale_at`. `Wait`,
`Transient`, `Misconfigured`, `Blocked` and an `Exception` keep the mark, and end the user's edits of this pass; a mark
older than `EDIT_GIVE_UP` (24 h) is cleared and logged instead. `Rejected` clears it and logs ids and code. No row's
`status` changes. A blocked or disabled user is skipped.

Cases: E4 on a one-off and on a repeating item (the done runs in a thread on a second connection; the fake's callback
waits only until that session is blocked; afterwards the message is edited to `done`); E17 (the old line shows `below`,
the others stay `live`); E18 (the edit is rejected: new message stands, rows stay `sent`); E19 (the check keeps its
tick); an edit that always fails is given up after 24 h; a tap during an edit leaves the row marked again; a second pass
edits nothing. The fake's `name` is `telegram`, which `sent_message.channel` requires.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_delivery_edits.py`

## Step 11: The sender `[inline: worker unavailable]`

Files: `src/brain/sender.py`, `src/brain/config.py`, `sender.example.toml`, `.gitignore`, `README.md`,
`tests/test_sender.py`, `tests/test_config.py`.

`sender.load_config()` reads `sender.toml`: `ticker_dsn` and `app_dsn`, and the optional numbers `poll_seconds` (10),
`retry_first_seconds` (60), `retry_cap_seconds` (1800), `send_gap_seconds` (1), `send_timeout_seconds` (10, for the
phase 8 channel). `config` gets a reader for optional positive numbers. `.gitignore` gets `sender.toml`, the example
file holds the two DSNs empty with a test like the ticker's, and the README says how it runs from phase 8.
`sender.run(config, channel, clock, holidays, once=False)` follows `ticker.run`: each connection checks `current_user`
and `session_user`; `ticker` only lists the users with a due pending row or a marked row; then as `app`, per user,
messages until none, then edits, every send spaced `send_gap_seconds`. It holds a user in memory until the instant of a
`Wait`. One user's failure is logged by id and the pass goes on; a database error reconnects; `Misconfigured` ends the
pass.

Cases: two users each get their own rows and no other's; a user with only a marked row is visited; a failure of one
user, and a failing edit, leave sending going; a held user gets nothing until the instant, rows queued meanwhile
included; `--once` semantics; a superuser DSN is refused; each config value missing, zero, negative or not a number;
the gap is kept, single lines after a rejected group included (a patched sleeper records it).

Test: `bash scripts/pg.sh uv run pytest -q tests/test_sender.py tests/test_config.py`

## Step 12: List and retry `[inline: worker unavailable]`

Files: `src/brain/delivery.py`, `tests/test_delivery_operations.py`, `tests/test_operations.py`.

`pending(conn, user_id)` and `failed(conn, user_id)` return id, item id, kind, `scheduled_for`, `tries`, `next_try_at`
and `error_code`, oldest first, up to 100. `retry(conn, user_id, outbox_id, at)` sets a `failed` row `pending`, with
`tries` 0 and `next_try_at` and `error_code` empty; returns whether it changed; `NotFound` for an unknown id.

Cases: each list holds only its status and its user; retry twice changes once; another user's id is `NotFound`; a
retried row of a done item is voided at the next send.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_delivery_operations.py tests/test_operations.py`

## Step 13: Acceptance, end to end `[inline: worker unavailable]`

Files: `tests/test_delivery_acceptance.py`, `docs/spec-delivery.md`.

Through `ticker.tick` and `sender.run(once=True)` with the fake channel: E1, E5, E8, E12 and E14 (`ticker` cannot
update `outbox` or read `sent_message`), and a morning check followed by a done and an edit. Check that each of E1-E19
has a test, and name it by its number. Record in the spec what changed it: `outbox.stale_at` (section 2), that the
sender makes the edits, that a one-off clock time goes off turn (section 3) and the decisions of this plan that the
spec did not hold.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_delivery_acceptance.py`

## Review fixes (steps 14-18)

The full-tier review (code and security) of the branch up to `f04b520` is done: 3 High, the rest Medium and Low. The
finish after step 18 does **not** review the whole feature again: one Opus medium re-review of `git diff f04b520..HEAD`,
then the full suite, roadmap, memory and PR (`Review: full`).

## Step 14: Ticking yesterday leaves today's reminder `[inline: worker unavailable]`

Files: `src/brain/follow_up_store.py`, `src/brain/outbox_store.py`, `src/brain/messages.py`,
`tests/test_delivery_voiding.py`.

High, confirmed: a daily item reminded on Sunday and Monday, Sunday ticked from the morning check (`done_on` Sunday),
voids Monday's pending row, or edits Monday's message to `done`. **Owner: check this rule**, it changes step 3 and
decision 55: after a done on a repeating item, a row whose `scheduled_for` is on or after the first day (user's zone)
of the occurrence the item now stands on is about that occurrence: it is not voided, not marked, and `_state` does not
call its line `done`.

Cases: the scenario above with the row pending and with it sent (both stay live); Monday's own done still silences it; a
weekly bill overdue and done is silenced; the old cases of the file are unchanged.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_delivery_voiding.py tests/test_messages.py tests/test_follow_up_repeats.py`

## Step 15: Line order and tests that miss breakage `[inline: worker unavailable]`

Files: `src/brain/messages.py`, `src/brain/delivery.py`, `tests/test_sender.py`, `tests/test_delivery_edits.py`,
`tests/test_delivery_send.py`, `tests/test_delivery_failures.py`, `tests/test_delivery_due.py`.

- High: `test_a_held_user_gets_nothing_until_the_instant` fails about half the time (equal `scheduled_for`, order by
  random row id). Give the later row a later instant.
- High: an edit reorders the lines of a group: the send sorts by (oldest `scheduled_for`, row id), `of_sent` by
  (`scheduled_for`, item id). One shared sort key; case: eight items due at the same instant keep their order.
- `test_a_tap_during_an_edit_marks_the_row_again` passes without `FOR UPDATE`: the tap's assertion is swallowed by
  `_answer_of`. Assert the edit answered `Sent`.
- E11 passes without the advisory lock: queue a new row inside `during_send` before the second worker; add two workers
  editing.
- One case each: a far-off wait is void; no allowed instant holds 30 minutes; edits still run after a `Transient` send;
  a `Wait` on an edit holds pending rows; a `Blocked` on an edit sets `blocked_at`; `send_single` checks user and lock.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_delivery_*.py tests/test_sender.py`

## Step 16: Mark what a change leaves wrong in the chat `[inline: worker unavailable]`

Files: `src/brain/follow_up.py`, `src/brain/items.py`, `tests/test_delivery_voiding.py`.

`keep_in` and `reschedule_in` that clear a pause call `mark_stale` (the message still says `snoozed`). Locking an item
(`is_private` becomes true) calls `mark_stale`: the sent button still carries the title in its link.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_delivery_voiding.py tests/test_follow_up_snooze.py`

## Step 17: Small hardening `[inline: worker unavailable]`

Files: `src/brain/channel.py`, `src/brain/delivery.py`, `src/brain/config.py`, `src/brain/db/session.py`,
`tests/test_channel.py`, `tests/test_config.py`, `tests/test_delivery_failures.py`.

- `Link.url`, `Line.title`, `Line.links`: `field(repr=False)`, so titles and phones stay out of logs.
- `_back_off` stores the transient code in `error_code`; a successful send clears it.
- `load_numbers`: refuse below 0.001 and above 86400 (`1e-9` is a zero pause, `1e300` an `OverflowError`).
- Annotate `check_dsn`, `connect_as`, `load_numbers`, `_read`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_channel.py tests/test_config.py tests/test_delivery_failures.py`

## Step 18: Notes for later phases `[inline: worker unavailable]`

Files: `docs/plan-r1.md`.

Under «Work that crosses phases»: phase 8's adapter sets `send_timeout` on its calls (rows are locked meanwhile),
returns short codes only, never provider text, and the `sender` command silences the `psycopg` logger as `ticker`'s
does; a changed phone or username does not update links already sent; `failed` lists the oldest 100 and nothing removes
a failed row of a done item (phase 9 or 10).

Test: `plan-next --check docs/plan-r1-delivery.md`
