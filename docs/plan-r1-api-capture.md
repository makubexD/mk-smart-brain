# Plan: R1 phase 10c, capture, done and snooze

Phase 10c of `docs/plan-r1-api.md`. Spec: `docs/spec-api.md` sections 2, 4, 5 and 6.2. Branch: `feat/r1-api-capture`.
Acceptance: R4 (capture), R5-R9.

At the end a key can write a line in plain Spanish, answer what capture asked, and mark items done, dropped, snoozed or
moved, with every change safe to repeat.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. A step runs its own tests only; the whole suite runs at the finish.
- Data is invented; the repository is public. No `now()` in SQL.
- An endpoint calls an operation; a rule lives in a plain module, never only in `api` or a Telegram module.
- Logs never hold a key, a body, a query string, a title, an amount, a phone number or an `Idempotency-Key`.
- `uv run ruff check` and `ruff format --check` pass on the changed files.
- The Telegram tests pass unchanged.

## Decisions made in this plan

**Owner: change any of them here before `/next`.**

| Choice | Value |
|---|---|
| Where the version goes | the body, field `version`, as `GET /v1/items/{id}` gave it |
| Capture parts and the version | none: a part has its own guards (its status, the direction, the entries' revision) |
| `Idempotency-Key` | 1 to 144 visible ASCII characters |
| How long a request is remembered | `api.toml` `request_keep_days`, 30 |
| Successful answers | 200, for every write |
| A refused request | nothing is stored: the same key runs again |
| 409 bodies | `{"error": "refused", "reason": ...}` with the fields of section "Refusals" |
| A repeat whose part now names only hidden things | the same status, with the part's `id` and `status` and no `value`. Its item being private is 404 |
| Undo already undone | 200 with `"changed": false` |
| Undo of a snooze on an item not snoozed | 409 |
| A bill's «done» | `amount` in the body; without it 409 `needs_amount` with the usual amount |
| `POST /capture/parts/{id}` | `action` is `confirm` or `remove` |
| What capture could not record | `not_recorded`: the kinds of the parts it refused; their words stay in the title |

The row about hidden things answers the roadmap's question on a repeated removal: the promise of spec section 4 (same
status and ids) holds, and the private filter takes the content away.

## The write path

One function, `api.writes.once`, around every `POST`:

1. `Idempotency-Key` missing or out of form: 422. Body checked (unknown fields refused; numbers and booleans strict).
2. In one `as_user` transaction: an advisory lock on `request:<key id>:<value>`, taken before every other lock. No
   other code takes it, so it adds no lock cycle.
3. A stored row: a different `request_hash` is 409 `key_reused`; the same one skips to step 5. The version is not
   checked again.
4. Else the operation, then the row (`status`, ids only), then rows older than `request_keep_days` are deleted.
5. The answer is built from the stored ids, in the same transaction, with current content and the private filter.

`request_hash` is SHA-256 of the method, the real path and the body as canonical JSON.

The length limit: the longest key derived from a value is `ledger:rest:api:<36>:<value>` (53 characters before the
value) and the longest suffix is `:up` (3). `MAX_NAME` is 200, so the value has at most 144.

## Refusals

| Exception | `reason` | Fields |
|---|---|---|
| `NotOpen` | `not_open` | `state` |
| `AlreadyDone` | `already_done` | |
| `NeedsAmount` | `needs_amount` | `usual_amount`, `currency` |
| `HasBalance` | `has_balance` | `left`, `currency` |
| `BalanceChanged` | `balance_changed` | `left`, `currency` |
| `AboveBalance` | `above_balance` | `left`, `currency` |
| `SeveralPeople` (422 today, becomes 409) | `several_people` | `people` (ids) |
| `HeldOpen` | `held_open` | `item_id`, null when private |
| `NeedsConfirmation` | `needs_confirmation` | `due` |
| the new `errors.Refused(reason)` | its own | |

`Stale` stays `{"error": "stale"}`. Money is a string, dates `YYYY-MM-DD`.

## Every write on an item

`actions.changing_item(conn, user, at, item_id, version=..., see_private=...)` around the `_in` form, so the order is:
locks, visibility (404), version (409), then `states.require_open` where the step says, then the change, then the sent
message marked for editing. The answer is `{"id", "version"}` and the step's extras; `version` is read after the change.

## Step 1: the `api_request` table `[inline: worker unavailable]`

Files: `src/brain/migrations/0022_api_request.sql` (new), `tests/seed.py`, `tests/test_api_request_schema.py` (new).

- `api_request`: `user_id`, `key_id`, `idempotency_key` (at most 144 characters, checked), `request_hash bytea`,
  `status smallint`, `result jsonb`, `created_at`. Primary key `(user_id, key_id, idempotency_key)`, foreign key
  `(user_id, key_id)` to `api_key`, an index on `(user_id, created_at)`. Row security forced, as `api_key`.
- `app` gets `SELECT`, `INSERT`, `DELETE`. No other role.

Cases: `app` cannot update a row or see another user's; a value of 145 characters is refused; `ticker` cannot read it;
`check_row_security` finds nothing.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_request_schema.py tests/test_isolation.py tests/test_roles.py tests/test_migrate.py tests/test_restore.py`.

## Step 2: remembering a request `[inline: worker unavailable]`

Files: `src/brain/api_requests.py` (new), `src/brain/api/settings.py`, `api.example.toml`,
`tests/test_api_requests.py` (new), `tests/test_api_settings.py`.

- `MAX_KEY = 144`, written as the sum above from `lists.MAX_NAME`; `well_formed(value)` (`[!-~]{1,144}`).
- `lock_in(conn, user_id, key_id, value)`, `find_in` (hash, status, result), `add_in`, `prune_in(conn, user_id, at,
  days)`.
- `request_keep_days`: whole, default 30.

Cases: a stored row is found by its key only, not by another key id; prune keeps a row of exactly `days` and removes an
older one; 144 accepted, 145, an empty value, a space and a non-ASCII character refused; for a value of 144, each of
`ledger:rest:api:<uuid>:<value>`, `rest:api:…:up` and `api:…:0` is at most `MAX_NAME`; the settings cases.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_requests.py tests/test_api_settings.py`.

## Step 3: the write path and the refusals `[inline: worker unavailable]`

Files: `src/brain/api/writes.py` (new), `src/brain/api/app.py`, `src/brain/errors.py`, `tests/test_api_writes.py` (new).

- `writes.once(request, who, body, work, render)` as "The write path", run through `database.run`, so a deadlock runs
  the whole of it again.
- The base body model: `extra="forbid"`, strict. `Versioned` adds `version`: an ISO instant with an offset.
- `errors.Refused(reason)` (a `ValueError`); the handlers give the reasons and fields of "Refusals".

Cases, with probe routes: no key header or a bad one, 422 and nothing run; the same key twice runs once and gives the
same status; another body or path, 409 `key_reused`; a work that raises stores nothing and the key runs again; two
threads with one key run once; each refusal's body; an unknown field, `"1"` for a number, a naive `version`, 422; the
header's value is in no log record.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_writes.py tests/test_api_app.py`.

## Step 4: done `[inline: worker unavailable]`

Files: `src/brain/api/actions.py` (new), `src/brain/api/app.py`, `src/brain/api/items.py`, `src/brain/api/shapes.py`,
`tests/test_api_done.py` (new), `tests/test_api_item.py`.

- `POST /v1/items/{id}/done`: `version`, `done_on?`, `rest?` (`paid`, `forgive`), `seen?` (whole), `amount?` (string).
- A dropped item: 409 `not_open`; a done one that does not repeat: the same.
- A bill (`line_facts.is_bill`): no `amount` raises `actions.require_no_amount` (409 `needs_amount`); with it,
  `actions.pay_bill_in` with the request's ledger key and `paid_on=done_on`. `rest` or `seen` on a bill: 422. `amount`
  on anything else: 422.
- Else `ledger.done_in`, with `seen` required whenever `rest` is given (422 without).
- Ledger and completion keys: `api:<key id>:<value>`.
- Answer: `completion_id`.
- `GET /v1/items/{id}` gains `money.revision` (`ledger.revision_in`): it is what `seen` sends.

Cases: a plain item; yesterday; a day after today, 422; a balance, 409 then `paid` with `seen`; `forgive` with an old
`seen`, 409; `forgive` on held money, 422; a bill without and with an amount; a repeating item twice with one version,
409 `stale`; a private item, 404; the same key twice, one completion.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_done.py tests/test_api_item.py`.

## Step 5: drop `[inline: worker unavailable]`

Files: `src/brain/api/actions.py`, `tests/test_api_drop.py` (new).

- `POST /v1/items/{id}/drop`: `version`, `balance?` (`keep`, `forgive`), `seen?` (required with `forgive`).
- `changing_item(waits=True)`, then `ledger.drop_in` with `see_private`. None: 409 `not_open`.
- Answer: `state` (`dropped`, or `done` when forgiving closed it), `completion_id` when there is one, `released` (ids,
  private ones left out, also on a repeat).

Cases: plain; a balance, 409 then each choice; waiters released and their message marked; a private waiter released and
not named; a retried `forgive` writes one entry.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_drop.py`.

## Step 6: the two undos `[inline: worker unavailable]`

Files: `src/brain/api/actions.py`, `tests/test_api_undo.py` (new).

- `POST /v1/items/{id}/undo-done`: `version`, `completion_id`. `POST /v1/items/{id}/undo-drop`: `version`.
- `ledger.undo_done_in` and `ledger.undo_drop_in` inside `changing_item`. Answer: `changed`.

Cases: a plain done, a bill's payment, a done with the rest and a forgiving drop go back; a completion of another item,
404; undone twice, `changed` false; an old version, 409; a private item, 404.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_undo.py`.

## Step 7: snooze, undo it, keep `[inline: worker unavailable]`

Files: `src/brain/api/actions.py`, `src/brain/follow_up.py`, `tests/test_api_snooze.py` (new).

- `follow_up.revision_in(conn, user_id, item_id)`: the snooze revision, 0 with no row.
- `snooze`: `version`, `choice`, `day?` (with `date` only, else 422). `require_open`; a choice not in
  `snooze_choices_in` now is 409 `not_offered`; `snooze_in` with `revision_in`, read after the version check. Answer:
  `ask` (whether the bot would ask to keep or drop).
- `undo-snooze`: `version`. `standing_snooze_in` None is 409 `not_snoozed`; else `actions.undo_snooze_in`.
- `keep`: `version`. `require_open`, `keep_in`.

Cases: each choice; `later` at the end of the day; `date` without `day`; a done item, 409; undo gives back the next
reminder; the same snooze key twice counts once (R6); private, 404.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_snooze.py tests/test_follow_up_snooze.py`.

## Step 8: reschedule, skip once, swap the turn `[inline: worker unavailable]`

Files: `src/brain/api/actions.py`, `src/brain/follow_up.py`, `tests/test_api_reschedule.py` (new).

- `reschedule`: `version`, `day`. `require_open`, `reschedule_in`. Answer: `previous` (a date or null).
- `skip-once`: `version`. The day skipped is the item's occurrence, read after the version check; none is 409
  `not_repeating`. `skip_once_in`.
- `swap-turn`: `version`. The anchor read the same way (`follow_up.turn_anchor_in`); no turns is 409 `no_turns`.
  `swap_turn_in`.

Cases: a one-off and a repeating item; a day past the next occurrence, 422; a skip of a bill with money, 422; turns
swapped once for one key; done items, 409.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_reschedule.py`.

## Step 9: capture says what it did not record `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `tests/test_private_capture.py`.

- `Captured.not_recorded: tuple[str, ...] = ()`: the kinds `_apply_rest` refused, and `amount` when it went with its
  money record. The bot does not read it.

Cases: money held for a person a private item already holds, without `see_private`: `money` and `amount` listed, the
words in the title, nothing recorded; an ordinary message: empty.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_private_capture.py tests/test_capture_create.py tests/test_capture_money.py`.

## Step 10: `POST /v1/capture` `[inline: worker unavailable]`

Files: `src/brain/api/capture.py` (new), `src/brain/api/app.py`, `src/brain/api/shapes.py`,
`tests/test_api_capture.py` (new).

- Body: `text`. `capture.capture_in(conn, user, at, text, "api", "<key id>:<value>", see_private=...)`, so the source
  key is `api:<key id>:<value>:0`.
- Answer: `kind` `item` (`item_id`, `version`, `parts`, `not_recorded`), `offer` (`parts`) or `answer` (`answer`,
  `person_id`, `rows` of `currency`, `amount`, `item_id`, `person_id`). A part is `id`, `kind`, `status`, `item_id`,
  `value`; without `see_private` they go through `capture_store.visible_parts_in` first.
- The stored row holds `not_recorded` only. A repeat calls `capture_in` again with the same source key, which makes
  nothing new; an item made private since is 404.

Cases: R9 «pagar la luz mañana» is the item `capture` makes; a question; an offered payment; «🔒 cita médica el
viernes» without `see_private`, 403 and no row anywhere (R5); the same key twice with a new person makes one item and
one person (R6); no log holds the text.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_capture.py`.

## Step 11: confirm a part `[inline: worker unavailable]`

Files: `src/brain/api/capture.py`, `tests/test_api_parts.py` (new).

- `POST /v1/capture/parts/{id}` with `action: "confirm"`, `choice?` (a string or a whole number, never a boolean),
  `above?` (`rest`, `raise`), `seen?`.
- A `date` part without `choice` is 422: a toggle is not repeatable. `above` without `seen` is 422.
- `capture.confirm_part_in`. Answer: `part`. A part neither offered nor swappable is answered as it stands.
- The stored row holds the part id. The answer: the part's item private and not seen, 404; else the part through
  `visible_parts_in`, and when that drops it, `id` and `status` only.

Cases: a currency, a payment on one of two items, above the balance (409 `above_balance`, then each way), several
people (409 `several_people`), a second held record (409 `held_open`, `item_id` null when private), a time swap; a
private item chosen, 404; the same key twice records once.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_parts.py`.

## Step 12: remove a part `[inline: worker unavailable]`

Files: `src/brain/api/capture.py`, `tests/test_api_parts.py`.

- `action: "remove"`: `capture.remove_part_in`; `choice`, `above` and `seen` with it are 422. Same answer and storage.

Cases: an applied person, category and money part taken back; a lock without `see_private`, 403; a part of a private
item, 404; a value changed since stays, with its status; a repeat after only private items use the person: the same
status, `id` and `status` and no `value`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_parts.py`.

## Step 13: the acceptance tests `[inline: worker unavailable]`

Files: `tests/test_api_write_acceptance.py` (new).

- A table of every `POST` under `/v1` (from `app.openapi()`); a route not in it fails. For each, without `see_private`:
  a private id in the path or the body gives 404 and writes nothing, and no answer or refusal holds a private id or
  word of `private_data`.
- R3 for writes: another user's item and part ids, 404.
- R4 for capture: a question about a person only private items use; no payment, deposit or wait offered on a private
  item.
- R7: each route without `Idempotency-Key`, 422; one key with another body, 409.
- R8: a repeating item done through the bot, then `done` with the old version: 409, one completion.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_write_acceptance.py tests/test_api_acceptance.py`.

## Step 14: the README `[inline: worker unavailable]`

Files: `README.md`.

- Beside the reading example: a capture and a «done» with `curl`, the `Idempotency-Key` header (the same value to
  retry), and reading the item for its `version` first.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_deploy_script.py`.

## Finish

- Full review with the security auditor (writes, input, private items), then `bash scripts/check.sh` and the whole
  suite in the background (about 25 minutes).
- Mark 10c done in `plan-r1-api.md` and update the project memory.
- Owner then: write through it from Home Assistant or a script, on a disposable copy with no real data.
