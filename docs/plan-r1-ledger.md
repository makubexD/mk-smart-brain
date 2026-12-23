# Plan: R1 phase 3, ledger

Phase 3 of `docs/plan-r1.md`. Spec: `docs/spec-ledger.md`. Branch: `feat/r1-ledger`, from `main`.

Covers M1-M15 and M17-M22. M16 and M23 need repeating items and are phase 5. «Closed without proof» waits for `proof`.
No command or button yet (phase 8): this phase is the database and the Python operations.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data is invented; no secrets or personal data in any file (the repository is public).
- Logs and error messages carry ids only: never amounts, titles or names. An exception may carry an amount in an
  attribute, never in its message or `repr`.
- No `now()`, `current_date` or `current_timestamp` in SQL; Python passes the instant in.
- Amounts are `Decimal` (or `int`) in Python and `numeric(18,4)` in SQL, never `float`.
- A step is accepted only when the whole suite also passes: `bash scripts/pg.sh uv run pytest -q`.
- Every operation is a pair: `name(conn, user_id, ...)` opens `as_user` and calls `name_in(conn, user_id, ...)`. Each new
  `_in` operation is added to `INSIDE` of `tests/test_operations.py`, with cases there for a naive instant and an
  unstorable key where it takes one (steps 5-8 include that file and run it).
- Amounts in returned dataclasses are `field(repr=False)`.
- New SQL functions, the trigger functions included, have a fixed `search_path` with `pg_temp` last.
- An operation that writes runs inside `items.changing` (today `_changing`): it locks the item first, raises `NotFound`
  for one the user cannot see, and is where phase 5 hooks in.
- **Nesting:** the SQL call runs in a savepoint of its own inside `changing` (or after the `FOR UPDATE` of step 7). A
  refusal rolls back only that inner one, and anything read for the exception is read before it leaves `changing`,
  whose rollback would release the item lock.
- **One lock order:** the item row first, then anything else. Every state and ledger function takes it, so a done, an
  entry and a change of counterparty on one item take turns.

## Decisions made in this plan

The spec does not settle these. Change any of them here before `/next`.

| Choice | Value |
|---|---|
| A reversal that leaves the balance at zero | does **not** close the item: a reversal cannot be reversed, so its undo would have nowhere to go. The user taps done |
| «Forgive it» when asked on drop | writes the `write_off`, which settles the debt: the item ends `done`, not `dropped`. With no `principal`, it ends `dropped` |
| Undo of a drop on a `held` item | refused, like undo of «Cerrar», when another is open for that person and currency |
| «One open `held` item per person and currency» | also holds when a counterparty is added later (a trigger on `item_person`); with no counterparty there is no limit |
| A second `counterparty` on a money item | refused |
| Decimals in an amount | at most two: a third is refused, so a balance never looks like zero when it is not |
| `occurred_on` | defaults to the user's today; a later day is refused |
| Currency | three capital letters; no list of codes |
| `advance` paid above `agreed_total` | allowed; what is left to pay shows zero |
| `usual_amount` and `occurrence_payment` | the column and the type exist; both are refused until phase 5 |
| Undo of `done` (closed by hand) or of a drop that wrote a `rest:` entry | the entry is reversed too, as in L3 |
| A request key reused with another amount | refused |
| Largest amount | below 10^14, what `numeric(18,4)` holds |

## SQL errors

The ledger and state functions raise these; Python turns each into an exception of `brain/errors.py`.

| Code | Meaning | Python |
|---|---|---|
| `LG001` | the balance would go below zero | `AboveBalance(left, currency)` |
| `LG002` | done on a debt or held money with a balance | `HasBalance(left, currency)` |
| `LG003` | reopening a `ledger:` completion whose entry is live | `ValueError` |
| `LG004` | another `held` item is open for this person and currency | `HeldOpen(item_id)` |
| `LG005` | isolation level is not `read committed` | not translated |
| `LG006` | the entry cannot be reversed | `ValueError` |
| `LG007` | the currency differs from the record's | `ValueError` |
| `LG008` | `ledger_entry` is append-only | not translated |
| `LG009` | the type is not allowed for the direction | `ValueError` |
| `LG010` | the item is dropped | `ValueError` |
| `LG011` | direction or currency changed, or money removed, with entries | `ValueError` |
| `LG012` | a second counterparty on a money item | `ValueError` |
| `LG013` | not a valid amount: `NaN`, zero or less, a third decimal, 10^14 or more | `ValueError` |
| `unique_violation` | the request key was used for something else | `ValueError` |

`AboveBalance`, `HasBalance` and `HeldOpen` are subclasses of `ValueError`.

No SQL error carries an amount, in its message or `DETAIL`: the server logs both. The functions check amounts
(`LG013`, a null one included) and refuse any other null argument they write, before any insert, so a table constraint
never prints a row. Python fills `left` and `currency` by reading
`item_balance` after the savepoint rolls back; the item lock taken before the savepoint still holds. `LG004` carries
the other item's id in `DETAIL`, for `HeldOpen(item_id)`.

## Step 1: Ledger tables `[inline: worker unavailable]`

Files: `src/brain/migrations/0005_ledger.sql`, `tests/seed.py`, `tests/test_ledger_schema.py`,
`tests/test_isolation.py`, `tests/test_views.py`.

The `conn` fixture of `test_views.py` deletes user A's items, which money now forbids (and `LG008` keeps the
entries). Build it from `fresh_database` instead: the full seed for user B, and for user A only the seeds from
`app_user` to `person`. Do not disable the trigger.

Create branch `feat/r1-ledger` from `main` first, unless it already exists. `money` and `ledger_entry` of
`spec-ledger.md` section 2, with forced row security and the policy of `0003_items.sql`. `spikes/ledger/schema.sql` is
a model for the trigger and the balance, not for the columns.

| Table | Constraints |
|---|---|
| `money` | unique `(user_id, item_id)`; key to `item` with `user_id`; direction one of the four; currency `^[A-Z]{3}$`; `agreed_total` above zero, not `NaN`, and only on `advance`; `usual_amount` above zero, not `NaN` |
| `ledger_entry` | key `(user_id, item_id)` to `money`; type one of section 3; `amount` above zero and not `NaN`; `occurred_on`, `recorded_at`, `request_key` not null; unique `(user_id, request_key)`, `(user_id, item_id, id)` and `(user_id, reverses_entry_id)`; key `(user_id, item_id, reverses_entry_id)` to that, so a reversal is of the same item; `reverses_entry_id` set exactly on a `reversal` |

A trigger refuses `UPDATE`, `DELETE` (per row) and `TRUNCATE` on `ledger_entry` with `LG008`. `item_balance` is a view
with `security_invoker`: `user_id`, `item_id`, `direction`, `currency`, `outstanding` (the live entries;
`occurrence_payment` counts nothing) and `missing` (no live entry). `app` gets `SELECT` on the three and nothing else.

`seed.py` writes, for the first item of each user, a money record of direction `advance` (so that the state tests can
still complete that item) and one `principal`.

Cases: M12 (`app` inserting, updating or deleting either table raises `InsufficientPrivilege`); M13 (update, delete and
truncate raise `LG008` as `owner`, with `app.user_id` set so that row security shows the rows, and as superuser); each constraint above refuses a bad row; the view is right for no
entry, a principal and a repayment, and a reversed entry; the isolation and schema checks pass.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_ledger_schema.py tests/test_isolation.py tests/test_setup.py tests/test_views.py`

## Step 2: Money records `[inline: worker unavailable]`

Files: `src/brain/migrations/0006_ledger_money.sql`, `tests/test_ledger_money_schema.py`.

Both are `SECURITY DEFINER`, owned by `owner`, `search_path = pg_catalog, public, pg_temp`, `EXECUTE` revoked from
`PUBLIC` and granted to `app`, refuse other isolation levels, and return null for an item they cannot see.

| Function | Does |
|---|---|
| `set_money(item_id, money_id, direction, currency, agreed_total)` | adds the record, or changes it. Direction and currency change only with no live entry (`LG011`). Refused with two counterparties (`LG012`), and for `held` when another open `held` item has the counterparty and currency (`LG004`) |
| `remove_money(item_id)` | deletes the record if the item has no entry at all (`LG011`); returns whether there was one |

The `held` check takes `pg_advisory_xact_lock` on a hash of user, person and currency, after the item lock. A trigger
on `item_person` (`BEFORE INSERT` of a `counterparty` on an item with money) locks the item and applies the same two
refusals; it runs as the caller and filters by `NEW.user_id`, since superuser writes skip row security. It counts only
counterparties with another `person_id`: adding the same one again stays a no-op (`ON CONFLICT DO NOTHING`).
`set_money` raises `LG013` for a bad `agreed_total`.

Cases: M14; add, change and remove; a change of `agreed_total` with entries is accepted; another user's item and no user
set change nothing; a second counterparty is refused from either side (money first, person first); the same
counterparty added twice, on a debt and on a `held` item, changes nothing; each bad `agreed_total` of `LG013`; a second open `held`
item for one person and currency is refused by `set_money` and by adding the person, and accepted for another currency,
another person, no person, or once the first is done; two `set_money` at once on two items for one pair: one is refused;
`repeatable read` is refused.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_ledger_money_schema.py tests/test_isolation.py`

## Step 3: State functions respect money `[inline: worker unavailable]`

Files: `src/brain/migrations/0007_ledger_states.sql`, `tests/test_ledger_states_schema.py`.

Move the body of `complete_item` into `complete_item_unchecked`, same parameters, which nobody but `owner` may execute.
`CREATE OR REPLACE` keeps the signatures and grants of `complete_item` and `reopen_item`. Both refuse other isolation
levels (`LG005`): an older snapshot would not see a new entry. After locking the item:

| Function | Adds |
|---|---|
| `complete_item` | a key starting `ledger:` raises `insufficient_privilege`; a key already used returns as today; then an open `owe`, `owed` or `held` item with a balance above zero raises `LG002` |
| `reopen_item` | a `ledger:` completion of this item, not yet undone, whose entry is live, on an item with a zero balance, raises `LG003` (an undone one returns false, as today); reopening a `held` item while another is open for the person and currency raises `LG004`, after the same advisory lock |

A completion belongs to a live entry when its key is `ledger:` plus that entry's `request_key`.

Cases: M20 (with entries written by the superuser), also for `held` and `owed`; an `advance`, an amount missing and a
zero balance complete; a retried key still returns its completion; M21; a `ledger:` key is refused; a balance added
between two connections' done and entry is seen (the done waits on the item lock); undo of a hand-made done on a `held`
item is refused while another is open; `repeatable read` is refused by both functions; settle, reopen by
`adjustment_up`, settle again, then undo of the first completion returns false. The cases of
`test_item_states_schema.py` still pass unchanged.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_ledger_states_schema.py tests/test_item_states_schema.py tests/test_isolation.py`

## Step 4: Entry functions `[inline: worker unavailable]`

Files: `src/brain/migrations/0008_ledger_entries.sql`, `tests/test_ledger_entries_schema.py`.

Two functions with the properties of step 2. Each locks the item, then the `money` row, then looks up `request_key`: a
key already written for this item (same type and amount, or the same reversed entry) returns that entry and does
nothing else; any other use raises `unique_violation`. Only then the refusals.

| Function | Does |
|---|---|
| `record_entry(item_id, entry_id, completion_id, entry_type, amount, currency, occurred_on, request_key, at)` | refuses a dropped item (`LG010`), a type the direction does not allow, `reversal` and `occurrence_payment` among them (`LG009`), a bad amount (`LG013`), another currency (`LG007`) and a balance below zero (`LG001`); writes the entry, then applies section 4 |
| `reverse_entry(entry_id, reversal_id, request_key, occurred_on, at)` | refuses a dropped item, a `reversal` or an entry already reversed (`LG006`) and a balance below zero; writes a `reversal` of the same amount and currency, then applies section 4 |

Section 4, after the write, for `owe` and `owed` only:

- `record_entry`: balance zero, a live `principal`, item open: `complete_item_unchecked` with key `ledger:` plus the
  entry's, `done_on = occurred_on`.
- either function: balance above zero, item `done`, its completion not undone has a `ledger:` key: `reopen_item`.

Cases: M1-M10, M15, M22; the retry of the settling payment after it closed the item; M4 and M5 with two connections;
each `-` of the section 3 table is refused; an item closed by hand is neither reopened by `adjustment_up` nor completed
again; a payment with no `principal` does not close; a reversal that leaves zero does not close; reversing a principal
that has payments is refused; a key used on another item, or with another amount, raises; each bad amount of `LG013`;
a null amount, day, key or instant is refused with no row in the error; no `psycopg` error holds an amount in its message or detail; `advance` never closes.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_ledger_entries_schema.py tests/test_isolation.py`

## Step 5: Set and remove money in Python `[inline: worker unavailable]`

Files: `src/brain/ledger.py`, `src/brain/errors.py`, `src/brain/items.py`, `tests/test_ledger_money.py`,
`tests/test_operations.py`, `docs/plan-r1.md`.

Rename `items._changing` to `changing`, also where `docs/plan-r1.md` names it. `ledger.py` declares the setting `default_currency` (`str`, default `PEN`,
three capital letters) in `settings.registry`. `add_person_in` of `items.py` goes through the same error helper as
below, since the trigger of step 2 fires there (`create_in` cannot reach it: a new item has no money). `set_money(conn, user_id, item_id, at, direction, currency=None,
agreed_total=None)`: with no currency a new record takes the setting and an existing one keeps its own. It sets every
field, so a null `agreed_total` clears it. `remove_money(conn, user_id, item_id, at)` returns whether there was one.
The exceptions of the table above go in `errors.py`, with one helper there that turns a `psycopg` error into them by
its code, used in a savepoint and raised `from None`. `errors.py` imports neither `items`, `states` nor `ledger`, which
all use it. One amount check in `ledger.py`, used for `amount` and `agreed_total`, raises `ValueError` unless the value
is exactly an `int` or `Decimal`, finite, above zero, with at most two decimals and below 10^14.

Cases: the default currency, also after the user changes the setting, and an existing record keeps its own; a bad
direction or currency, `agreed_total` as `float`, `NaN`, infinity, zero, negative, a third decimal or 10^14, or off an
`advance`, raises `ValueError` and writes nothing;
another user's item raises `NotFound`; `add_person` of a second counterparty raises `ValueError`, and of a counterparty
with another open `held` item `HeldOpen`; after a caught refusal the transaction still commits; no message or `repr` holds
an amount.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_ledger_money.py tests/test_items_edit.py tests/test_operations.py`

## Step 6: Entries in Python `[inline: worker unavailable]`

Files: `src/brain/ledger.py`, `tests/test_ledger_entries.py`, `tests/test_operations.py`.

`record(conn, user_id, item_id, at, entry_type, amount, request_key, currency=None, occurred_on=None)` and
`reverse(conn, user_id, entry_id, at, request_key)` return `Recorded(entry_id, new, completion_id, reopened)`:
`completion_id` when this entry closed the item (the notice with undo, I1), also on a retry: it is the completion with
key `ledger:` plus the entry's. `record` and `reverse` refuse a `request_key` starting `ledger:`, `fix:`, `rest:` or
`undo:`; the operations that build those keys call an inner function. `history(conn, user_id, item_id)` returns
the entries by `recorded_at`, reversals first, then `id`, each with `reversed`. An item with no money record raises
`ValueError`, and so does a key used for something else.

`set_money` gains the one-step currency fix: when the only live entry is one `principal`, the currency differs **and
the direction does not** (else `LG011`, since reversing first would let both change), it reverses it, changes the record and writes it again with the same day, in one transaction, keys `fix:reverse:` and
`fix:principal:` plus the old entry's id. A retry finds the currency already set and writes nothing.

Cases: M1-M3, M6, M8-M10 through these functions; `new` false on a retry, which keeps its `completion_id`; a reserved key is refused; `occurred_on` near midnight is the user's
day, and a later day is refused; `AboveBalance` carries what is left; another user's item or entry raises `NotFound`;
the currency fix keeps the amount and day, leaves three entries, and is refused with a second live entry, or when the
direction changes too (nothing written); history marks the reversed ones and lists the fix's reversal before its new
principal; a key used on another item raises `ValueError`; each bad amount of step 5.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_ledger_entries.py tests/test_ledger_money.py tests/test_operations.py`

## Step 7: Done, drop and undo on money items `[inline: worker unavailable]`

Files: `src/brain/ledger.py`, `src/brain/states.py`, `tests/test_ledger_close.py`, `tests/test_states.py`,
`tests/test_operations.py`.

These four are what command, button, API and tool call for **every** item (section 7); on one without money they pass
straight to `states`. `states.done_in`, `undo_done_in` and `undo_drop_in` lock the item (`FOR UPDATE`) before their
savepoint and translate the new errors, so a direct call gets `HasBalance`, `HeldOpen` or `ValueError`, not a database
error. `states.done_in` refuses a `request_key` starting `ledger:` with `ValueError`, before the database does.

The entry that `rest` or `"forgive"` writes has the key `rest:` plus the request key. `done` and `drop`, under the item
lock and in this order (section 5 of the spec):

1. Look up that entry, then (`done` only) the completion with the request key. Found on this item: a retry, which
   returns what the first call did. Found on another item, or written by the other operation (`done` finds an entry but
   no completion; `drop` finds a `repayment`): `ValueError`.
2. The item is not open: return None.
3. Only now validate `rest` or `balance`, and check the balance.

| Operation | Does |
|---|---|
| `done(..., item_id, request_key, at, done_on=None, rest=None)` | a debt or `held` item with a balance and no `rest` raises `HasBalance`. `rest="paid"` records a `repayment` of the balance, `"forgive"` a `write_off` (not `held`); with `done_on` as its `occurred_on`; then closes by hand if the entry did not. Returns `states.Done` or None |
| `drop(..., item_id, request_key, at, balance=None)` | with a balance and `balance=None` raises `HasBalance` (not for `advance`). `"keep"` drops; `"forgive"` records the `write_off`, and drops only if that did not close the item. Returns `Dropped(state, completion_id)`, the id for the undo notice when it ended `done`, or None |
| `undo_done(..., item_id, completion_id, at)` | a completion that an entry caused, not yet undone: reverses that entry, key `undo:` plus the completion id. Otherwise `states.undo_done_in`, then reverses a live `rest:` entry of that completion's key (key `undo:` plus the completion id), in the same transaction. Returns whether it changed |
| `undo_drop(..., item_id, at)` | `states.undo_drop_in`; if it changed, reverses the live `rest:` entry recorded at the item's `closed_at` (read before reopening), key `undo:` plus that entry's id |

«No cerrar» is the caller not calling again.

Cases: each row of section 4 about done, drop and undo; `rest` and `balance` values that do not apply raise on an open
item; `drop` twice and two `done` with `rest` and different keys return None; one key for a forgiving drop and then a
`done`, and for a `done` with `rest="paid"` and then a `drop`, raises; a late retry of a plain `done`, after a
balance was added, returns the same completion; a `rest:` key or completion key of another item raises; a `ledger:` key
is refused by `states.done` and `ledger.done`, with and without `rest`; undo of `done` with `rest` on a `held` item and
on a debt without `principal`, and undo of a forgiving drop, bring the balance back, and undoing that `done` twice
writes one reversal; after forgive, undo, drop with `"keep"` (`ledger.drop` gives the entry and the close the same
`at`), the next undo reverses nothing; `done_on` in the past dates the
entry; a retried
`done` with `rest` writes one entry and one completion and returns the same id, for both values of `rest`, also on a
`held` item; a retried `drop` with `"forgive"` writes one entry; undo twice changes nothing; an item without money behaves as
in `test_states.py`; B-numbered cases still pass.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_ledger_close.py tests/test_states.py tests/test_operations.py`

## Step 8: Balances, totals and payment by person `[inline: worker unavailable]`

Files: `src/brain/ledger.py`, `tests/test_ledger_balances.py`, `tests/test_operations.py`.

`balance(conn, user_id, item_id)` returns direction, currency, outstanding, missing, `agreed_total` and `left_to_pay`
(only with a total). `totals(conn, user_id, person_id=None, project_id=None)` sums the open money items by direction
and currency, and lists the ids with a missing amount without summing them; a person is the `counterparty`.
`open_with(conn, user_id, person_id, direction, currency=None)` returns the ids of the open money items of that
counterparty: one takes the payment, several mean ask, none means offer to create.

Cases: M11, M17, M18, M19; two currencies are never added; `held` sits under its own direction, not `owe`; another
user's items are absent; the five rows of the section 8 shape check, built with `items.create`, `set_money` and
`record`, read back as the table says.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_ledger_balances.py tests/test_operations.py`

## Notes for later phases

- Phase 5: repeating items add `usual_amount` to `set_money` (drop and recreate it), allow `occurrence_payment` in
  `record_entry`, exempt them from `LG002` and from totals (M16, M23), and refuse a repeat on a live `principal`.
- Phase 8: `default_currency` is declared only once `brain.ledger` is imported; whatever lists the settings imports the
  modules that declare them, as `texts.MODULES` does.
- Phase 7: an entry read from free text is recorded only after a tap; use `open_with` for payment by person.
- Phases 8 and 10: call `ledger.done`, `drop`, `undo_done` and `undo_drop`, not those of `states`. «Guardado» is `totals` and the
  items of direction `held`. Turn ids into `uuid.UUID` and amounts into `Decimal` before calling.
