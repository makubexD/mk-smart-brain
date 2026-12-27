# Plan: R1 phase 10a, API groundwork

Phase 10a of `docs/plan-r1-api.md`. Spec: `docs/spec-api.md` section 6, first group, with sections 2 (version) and 5
(private items). Branch: `feat/r1-api`.

No endpoint and no change in what the bot does. The rules that live in the Telegram modules move to plain modules, the
item version is checked, and reads can leave private items out.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first for new behavior. A step that only moves a rule adds tests of the plain function and leaves every existing
  test file unchanged: they must still pass.
- A rule is moved as it is. It is not added inside a low-level operation that `capture` or `swipes` also call.
- New parameters default to today's behavior (`see_private=True`, `version=None`).
- Data is invented; the repository is public. No `now()` in SQL. No new text or number in code.
- A step runs its own tests only. The whole suite runs at the finish.
- `uv run ruff check` and `ruff format --check` pass on the changed files.

## Decisions made in this plan

**Owner: change any of them here before `/next`.**

| Choice | Value |
|---|---|
| Where the moved rules live | `actions.py` (items) and `money_actions.py` (money); the trip rule in `availability` |
| «Two trips never share days» | moved exactly as the bot does it: only a move to the **same** first and last day is refused, overlapping trips are allowed. Widening it would change the bot |
| A refusal | an exception of `errors.py`; the bot words it as today, the API will map it to a status |
| «Used only by private items» | a person, project or category that at least one item uses, all of them private. One nothing uses stays visible |
| The version | `item.updated_at`, compared for equality, after the locks |

## Step 1: refusals, open items and the version `[inline: worker unavailable]`

Files: `src/brain/errors.py`, `src/brain/states.py`, `src/brain/actions.py` (new), `src/brain/item_taps.py`,
`src/brain/answers.py`, `tests/test_actions.py` (new).

- `errors`: `NotOpen(state)` and `Stale`.
- `states.state_of(conn, user_id, item_id) -> str` (`NotFound` when there is none) and `require_open(...)`, raising
  `NotOpen`. `item_taps._state` and `_not_open` use them, and so do the inline state queries of `answers.py`.
- `actions.lock_for_change(conn, user_id, item_id, *, other_id=None, waits=False, adding=False, schedule=False,
  version=None)` (`see_private` comes in step 15): waits, then items in id order (with `waits=True` the items that wait for
  `item_id` are read after the waits lock, which freezes that set, and locked in the same id-ordered set), then `Stale` unless `version` is None or equals the item's `updated_at`. `item_taps.on_item` calls it. With `adding=True` it first takes `lists.take_turns_adding`, and with `schedule=True`
  `follow_up_store.schedule_lock`: both come before any item lock. It runs inside the caller's `as_user`.
- `actions.changing_item(conn, user_id, at, item_id, *, other_id=None, waits=False, adding=False, schedule=False,
  version=None)`: a context manager that takes the same arguments, runs inside the caller's `as_user` (it never opens
  one), passes them all to `lock_for_change`, runs the body in a savepoint and, on a normal exit, calls
  `outbox_store.mark_stale` for the item. The bot keeps its own marking in `on_item`; the API will use this one. A body
  that calls `take_in` needs `adding=True`, and one that sets a trip choice with a `trip_id` needs `schedule=True`:
  taking those locks after an item lock can deadlock with the bot.
- The new errors of steps 1, 5, 7 and 14 are `ValueError` subclasses, as the others in `errors.py`; a caller catches
  them before its general `except ValueError`.

Cases: open passes, done and dropped raise `NotOpen`, another user's item is `NotFound`; the right version passes, an
older one raises `Stale` and writes nothing; after `changing_item` the item's sent message is marked, after an
exception inside it nothing is written.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_actions.py tests/test_tap_done.py tests/test_tap_more.py tests/test_tap_snooze.py tests/test_view_taps.py tests/test_swipes.py tests/test_states.py tests/test_view_answers.py`.

## Step 2: dates `[inline: worker unavailable]`

Files: `src/brain/actions.py`, `src/brain/view_taps.py`, `src/brain/answers.py`, `tests/test_actions.py`.

- Move `offered_roles`, `_repeating_role` and `set_day_in` from `view_taps` to `actions`; the bot calls them there.

Cases: a clock time keeps its hour; a range keeps its length; the driving date reschedules; on a repeating item the
roles above the repeating one are not offered.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_actions.py tests/test_view_taps.py tests/test_view_answers.py tests/test_answers_dates.py`.

## Step 3: category, project and people `[inline: worker unavailable]`

Files: `src/brain/actions.py`, `src/brain/view_taps.py`, `src/brain/answers.py`, `tests/test_actions.py`.

- Move `give_in`, `held_entries` (now `_held`), `is_fixed` and the body of `_take_away` as `take_away_in(...) -> bool`
  (False when the item does not have it or it can only be replaced). The bot words the False.

Cases: a money item's counterparty is replaced and cannot be removed; a refused replacement keeps the old one;
removing the last `with` person ends the turns; an archived entry is `NotFound`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_actions.py tests/test_view_taps.py tests/test_view_answers.py tests/test_answers.py tests/test_view_reminders.py`.

## Step 4: turns, trip choice and undoing a snooze `[inline: worker unavailable]`

Files: `src/brain/actions.py`, `src/brain/view_taps.py`, `src/brain/item_taps.py`, `tests/test_actions.py`.

- `set_turn_days_in(conn, user_id, item_id, at, days)`: the same length writes nothing. The presets stay in the bot.
- `set_pause_choice_in(conn, user_id, item_id, at, needs_home)`: the same value writes nothing, so a confirmed pause
  stays. Only for the choice outside a trip review (`trip_id` None).
- `undo_snooze_in(conn, user_id, item_id, at, revision) -> bool`: moves `item_taps._undo_snooze`'s working out of the
  state before (no pause, count one less, never below 0).

Cases: the same turn length keeps whose turn it is; another restarts; the same trip choice keeps the confirmation; an
undo with an old revision is False and writes nothing.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_actions.py tests/test_view_taps.py tests/test_tap_snooze.py tests/test_view_reminders.py`.

## Step 5: done once and a bill's payment `[inline: worker unavailable]`

Files: `src/brain/errors.py`, `src/brain/actions.py`, `src/brain/item_taps.py`, `src/brain/answers.py`,
`tests/test_actions.py`.

- `errors`: `AlreadyDone`, `NeedsAmount(usual, currency)` (both may be None).
- `check_done_count(conn, user_id, item_id, count)`: `AlreadyDone` when `line_facts.done_count` differs: a repeating
  item is not done twice from one old view. `item_taps._done` uses it.
- `require_no_amount(conn, user_id, item_id)`: `NeedsAmount` for a bill.
- `pay_bill_in(conn, user_id, item_id, at, amount, request_key, currency=None, paid_on=None) -> ledger.Recorded`:
  refuses a dropped item (`NotOpen`) and one that is not a bill (`ValueError`), then records `occurrence_payment`.
  `item_taps._pay_usual` and `answers._amount_apply` use it, keeping their own stale checks and keys.

Cases: an old count raises and writes nothing; a bill with and without a usual amount; a payment of a date closes it;
the same key twice records once.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_actions.py tests/test_tap_done.py tests/test_tap_check.py tests/test_answers_bills.py`.

## Step 6: money record and fields `[inline: worker unavailable]`

Files: `src/brain/money_actions.py` (new), `src/brain/view_money.py`, `src/brain/answers.py`,
`src/brain/screens.py` (it calls `offered_in`), `tests/test_money_actions.py` (new).

- Move `offered_in`, `fields_in`, `set_field_in`, `held_item_in` (the title is now a parameter) and `_keeps_in`.
- `change_direction_in(...)` and `change_currency_in(...)`: the two branches of `view_money.apply_in`: the same value
  writes nothing, and a change of currency keeps an advance's total.

Cases: an advance's total survives a change of currency; the same direction writes nothing; an amount in another
currency is refused; held money of a person goes to the open item or a new one; the same key gives the same item.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_money_actions.py tests/test_view_money.py tests/test_money_screens.py tests/test_view_answers.py tests/test_item_view.py tests/test_screens.py`.

## Step 7: reversing an entry `[inline: worker unavailable]`

Files: `src/brain/errors.py`, `src/brain/money_actions.py`, `src/brain/view_money.py`, `tests/test_money_actions.py`.

- `errors`: `AlreadyReversed`, `NotReversible`.
- `reverse_shown_in(conn, user_id, item_id, entry_id, at, request_key)`: `NotFound` for an entry that is not the
  item's or is itself a reversal, `AlreadyReversed`, `NotReversible` when `ledger.reversible_in` is False;
  `AboveBalance` passes through. `view_money._reverse` words each as today.

Cases: one per refusal, and a reversal that works.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_money_actions.py tests/test_view_money.py tests/test_money_screens.py`.

## Step 8: moving a trip `[inline: worker unavailable]`

Files: `src/brain/availability.py`, `src/brain/trip_taps.py`, `tests/test_availability_days.py`.

- `availability.move_trip_in(conn, user_id, at, trip_id, first_day, last_day)`: `NotFound` for a trip that is over,
  `ValueError` when another coming trip has those days or the new last day is past. It keeps the name. It takes the
  schedule lock before it reads the trips. `trip_taps.answer_in` uses it.

Cases: moved and keeping its name; onto another's days refused; a past trip `NotFound`; past days refused.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_availability_days.py tests/test_trip_screens.py`.

## Step 9: every change moves the version `[inline: worker unavailable]`

Files: `tests/test_item_version.py` (new), `src/brain/states.py`, `src/brain/ledger.py`,
`src/brain/lists.py`, and the other operations the table shows to be wrong.

- A parametrised test: one row per operation that changes an item, asserting `updated_at` moved: title and each field,
  date set and removed, person, link (both items), money record, currency, usual amount, entry, reversal, repeat, turns
  and swap, wait set and removed, pace, on-ignore, moment, needs-home, snooze and its undo, keep, reschedule,
  skip once, done (one-off and repeating), drop, undo of a drop, **undo of a done as four rows** (one-off, repeating,
  a bill's payment, a done with `rest`), removing a category (its items lose it), and **the items released when the one they wait for is
  dropped**.
- And rows asserting it does **not** move: a recompute of the next reminder, a trip or week change, a repeated request
  with the same key, a send by the ticker.
- Fix each failing row in the operation that writes, with a `now` passed from Python. Already known to fail: undo of
  a repeating done and of a bill's payment (`states._reopen` and the early return of `ledger.undo_done_in` never write
  `updated_at`), and `lists.remove_category_in`, which gets an optional `at` (None writes no version, as today) and with it locks the category's items in id order and updates
  them before the delete.
- **Lock order for released items:** never update a waiter's `item` row after its `follow_up` row is locked. After
  `lock_waits`, `ledger.drop_in` and `states.drop_in` lock the item and its waiters together in id order, before any
  `follow_up` lock. A concurrency test like the one in `tests/test_follow_up_close.py` covers a drop against an edit of
  a waiter.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_item_version.py tests/test_follow_up_operations.py tests/test_follow_up_close.py tests/test_follow_up_repeats.py tests/test_items_edit.py tests/test_states.py tests/test_ledger_close.py tests/test_follow_up_bills.py tests/test_lists.py`.

## Step 10: private items in the item reads `[inline: worker unavailable]`

Files: `src/brain/views.py`, `tests/private_data.py` (new), `tests/test_private_reads.py` (new).

- `see_private: bool = True` on `listing`, `count`, `today`, `count_today`, `item_in`, `linked_in`, `get` and their
  `_in` forms. `_mentions` takes it by position (a test replaces that function with `lambda *args`). False: a private item is in no
  list or count, `item_in` and `get` raise `NotFound`, and links and
  mentions leave it out.
- `tests/private_data.py`: one public and one private item, each with money, a person, a project, a link, a mention, a
  due date and a wait on the private one; later steps reuse it.

Cases: each read with False leaves the private item out; with True all is as before.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_private_reads.py tests/test_views.py tests/test_item_view.py tests/test_view_taps.py`.

## Step 11: private items in money, waits and the trip review `[inline: worker unavailable]`

Files: `src/brain/ledger.py`, `src/brain/follow_up.py`, `src/brain/availability.py`, `tests/test_private_reads.py`.

- `see_private` on `totals`, `open_balances`, `open_with` (through `_open_money`), `balance` and `history` (`NotFound`),
  `rhythm_in` (`awaited_id` None for a private awaited item) and `review_in`.

Cases: a total, an open balance, held money, a wait and a trip review each without the private item; with True
unchanged.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_private_reads.py tests/test_ledger_balances.py tests/test_ledger_money.py tests/test_availability_review.py tests/test_follow_up_operations.py`.

## Step 12: names used only by private items `[inline: worker unavailable]`

Files: `src/brain/lists.py`, `tests/test_private_reads.py`.

- `see_private` on `entries`, `match`, `named_in` and their `_in` forms: False leaves out a person, project or category
  used only by private items.
- `require_visible_entry_in(conn, user_id, kind, entry_id)`: `NotFound` for such an entry.
- `take_in(..., see_private=True)`: with False, a name that matches only hidden entries raises a plain `ValueError`
  (taken) with no id, for all three kinds, restores nothing, and `SeveralPeople` and `ArchivedName` carry visible ids
  only. `person` has no unique name index, so `add_in` would make a second person: the API creates names through
  `take_in` only.

Cases: used by a private item only, hidden; by both, shown; by none, shown; `take_in` of a hidden name refused for each kind.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_private_reads.py tests/test_lists.py`.

## Step 13: capture answers and offers nothing private `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `src/brain/capture_store.py`, `tests/test_private_capture.py` (new).

- `see_private` on `capture` and `capture_in`, passed to the totals and balances of a question, the people it names,
  the payment offer, `known_in` (people, projects, categories, held items) and the pay items of a wait.
- A new name that only a private entry has stays in the title, as a refused part does.

Cases: «¿cuánto me debe Ana?» without the private debt, and `no_one` for a person only private items use; «Ana me pagó
50» offers no private item; a deposit is not offered on a private held item; a wait is not set on a private pay item;
with True as before.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_private_capture.py tests/test_capture_about.py tests/test_capture_money.py tests/test_capture_confirm.py tests/test_capture_guards.py`.

## Step 14: such a key cannot make or unmake a private item `[inline: worker unavailable]`

Files: `src/brain/errors.py`, `src/brain/actions.py`, `src/brain/capture.py`,
`src/brain/read_links.py`, `tests/test_private_capture.py`.

- `errors`: `PrivateRefused`.
- `actions.check_private_change(see_private, fields)`: `PrivateRefused` when `see_private` is False and `is_private`
  is among the fields, whatever its value.
- `capture_in` with `see_private=False` raises `PrivateRefused` before anything is written: (a) when
  `read_links.is_locked(text)`, checked before `_read_about`; (b) when the reading has a `lock` part, checked right
  after `_read` and before the deposit, `lock_waits` and `_create`; (c) when the rules failed, when a lock mark or word
  is anywhere in the text. `is_locked` is taken out of the lock rule (start of the message) and used by both.
  (b) is needed because `parse.read` blanks date words first, so «mañana 🔒 …» is a lock line too.

Cases: «🔒 cita médica el viernes», «privado: …», «mañana 🔒 cita médica» and «el viernes privado cita médica» refused
with nothing stored; a plain line is made; the same with True makes a private item; with a failing rule, a lock line
with and without a leading date stores nothing.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_private_capture.py tests/test_capture_create.py tests/test_read_links.py`.

## Step 15: private item ids in item writes `[inline: worker unavailable]`

Files: `src/brain/errors.py`, `src/brain/states.py`, `src/brain/actions.py`, `src/brain/money_actions.py`,
`src/brain/ledger.py`, `src/brain/follow_up.py`, `tests/test_private_writes.py` (new).

- `states.require_visible_in(conn, user_id, item_id, see_private)`: `NotFound` for a private item when False.
- `lock_for_change` and `changing_item` take `see_private=True`. After the locks, both ids are checked **before** the
  version is compared (a private item must not answer `Stale`). `next_reminder`, `owed`, `rhythm` and the item of an
  entry (`reverse_shown_in`) are checked the same way.
- No answer carries a private id:
  - `HeldOpen.item_id` may be None. One context manager, `states.hiding_holder(conn, user_id, see_private)`, raises it
    again with None when the holder is private; `changing_item` uses it.
  - `held_item_in(..., see_private=True)`: with False, a private holder is not returned: it raises `HeldOpen(None)`.
    An item the same key made earlier that is private now is `NotFound`.
  - `states.drop_in` and `ledger.drop_in` take `see_private=True`: with False, private waiters are still released and
    versioned but left out of `released`.

Cases: a private pay item as a wait; a private holder of held money (undo-drop, a repeated key); a private waiter
released; both ids of a link; a private item with an old version (`NotFound`).

Test: `bash scripts/pg.sh uv run pytest -q tests/test_private_writes.py tests/test_actions.py tests/test_money_actions.py tests/test_ledger_close.py tests/test_states.py tests/test_follow_up_close.py`.

## Step 16: private ids in capture parts `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `src/brain/capture_store.py`, `src/brain/actions.py`, `tests/test_private_writes.py`.

- `confirm_part(_in)`, `remove_part(_in)` and `capture._earlier` take `see_private`. With False: `NotFound` when the
  part's item or the chosen item is private; `known_in` and `take_in` are filtered; removing a `lock` part of an item
  that is no longer private is `PrivateRefused` (on a private item it is `NotFound`). `confirm_part_in` uses
  `states.hiding_holder`.
- With False, every returned `Stored` goes through `capture_store.visible_parts_in`: it drops parts whose `item_id` is
  private and a `wait` part whose `value['item_id']` is private, and removes private entries from `value['items']` and
  hidden ids from `value['people']`. `_earlier` raises `NotFound` only when the item the message made is private, or
  nothing is left.
- With False, a chosen person goes through `require_visible_entry_in` (`_confirm_person`, and `actions.give_in`, which
  takes `see_private`).

Cases: a payment or a payment above the balance on a private item; a new payment or new person with a hidden name; a
hidden person chosen by id; removing a lock part (both answers); a repeated message whose item was made private since;
a payment offered on two items with one made private since (confirm and repeat); a wait whose pay item and a deposit
whose held item were made private; a confirmed direction against a private holder.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_private_writes.py tests/test_private_capture.py tests/test_actions.py tests/test_capture_confirm.py tests/test_capture_confirm_links.py tests/test_capture_remove.py tests/test_part_taps.py`.

## Finish

- Full review (the diff touches private data and money), then `bash scripts/check.sh` and the whole suite in the
  background (about 25 minutes).
- Mark 10a done in `plan-r1-api.md` and update the project memory.
