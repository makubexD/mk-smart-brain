# Plan: R1 phase 10d, editing and money

Phase 10d of `docs/plan-r1-api.md`. Spec: `docs/spec-api.md` sections 4, 5 and 6.3. Branch: `feat/r1-api-editing`.
Acceptance: R4 (writes), R14.

At the end a key can create and edit items, their dates, people, links, reminder settings and money, record and reverse
entries, keep money for someone, and add, remove and restore categories, projects and people.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. A step runs its own tests only; the whole suite runs at the finish.
- Data is invented; the repository is public. No `now()` in SQL.
- An endpoint calls an operation; a rule lives in a plain module, never only in `api` or a Telegram module.
- Logs never hold a key, a body, a query string, a title, a note, a name, an amount or an `Idempotency-Key`.
- `uv run ruff check` and `ruff format --check` pass on the changed files.
- The Telegram tests pass unchanged.
- A step that adds a route adds its row to the route table of `tests/test_api_write_acceptance.py` and runs that file
  too.
- `lists.require_visible_entry_in` defaults to `see_private=False`: always pass `see_private=who.see_private`.

## Decisions made in this plan

**Owner: change any of them here before `/next`.**

| Choice | Value |
|---|---|
| `PUT`, `PATCH`, `DELETE` | as `POST`: `Idempotency-Key`, a JSON body, `version` in the body for an item. An empty body means `{}` |
| Dates, people, links | one per request: `PUT` adds or moves one, `DELETE` takes one away. No request replaces a whole set |
| Dates through the API | days only: a date with an hour or a range keeps it, as in the bot |
| Removing what is not there | 200, nothing changes, the version included; money without a record is the exception (409) |
| Category, project, person on an item | by id only, and an archived one is 404; a new name is made with `POST /categories`, `/projects`, `/people` |
| Creating a name that exists | answers the existing entry's id, restored if it was archived, as a name typed to the bot |
| `note` in `PATCH` | a text replaces it, `null` removes it, a blank text is 422. `add_note` adds a line, and not with `note` |
| Editing a done or dropped item | 409 `not_open`, as in the bot; reversing an entry is the exception |
| A new link or wait with a done item, a dropped one or held money | 422 for a link (the bot does not offer it); a wait keeps today's rule (open only) |
| `DELETE /categories/{id}` used by a private item too | removed: that item becomes uncategorised |
| Words and contact details of a person, renaming | not in this phase (spec D7 and section 6.3) |
| A refusal caused by the item's state that the operation raises as `ValueError` | 422, as in 10c |
| A key without `see_private` and a wait on a private item | `waits_for` reads null and `PUT` replaces the wait; accepted |
| A request with no `version` repeated after it was forgotten (`request_keep_days`) | runs again: `POST` and `restore` un-archive, `DELETE` archives |
| A trip's pause review | phase 10e; `needs-home` here is the choice outside a trip |

## The write path

`writes.once`, as in 10c. Every change to an item is inside `actions.changing_item(..., version=, see_private=)`, then
`states.require_open` unless the step says otherwise, then the operation. The answer is `{"id", "version"}` and the
step's extras, read fresh through the private filter.

Every id in a body is checked: an item with `other_id` of `changing_item`, a category, project or person with
`lists.require_visible_entry_in`. Each gives 404.

## New refusals

| Case | Status, `reason` |
|---|---|
| removing the counterparty of a money item | 409 `fixed` |
| `total` or `usual` the item does not take | 409 `field_not_taken` |
| `DELETE` money of an item without a record | 409 `no_money` |
| `DELETE` money of an item with entries | 409 `has_entries` |
| an entry type the item does not take | 409 `not_taken` |
| `above` when the balance is not the one seen | 409 `balance_changed`, `left`, `currency` |

## Step 1: `POST /v1/items` `[inline: worker unavailable]`

Files: `src/brain/api/edit.py` (new), `src/brain/api/writes.py`, `src/brain/api/actions.py`, `src/brain/api/app.py`,
`tests/test_api_create.py` (new), `tests/test_api_writes.py`,
`tests/test_api_write_acceptance.py`.

- `writes.body`: an empty body is read as `{}`, in the model and in the hash.
- The helpers of `api/actions.py` that read the item and answer `id` and `version` move to `writes.py`, so that
  `edit.py` shares them.
- `category_id` and `project_id` must be among `lists.entries_in(..., see_private=)`, as `actions.give_in` checks: an
  archived one is 404. `require_visible_entry_in` takes archived ones.
- The route table of the acceptance test reads every `post`, `put`, `patch` and `delete`, is keyed by method and path, and its helper no longer reads the last path
  segment as the action.
- Body: `title`, `note?`, `category_id?`, `project_id?`, `urgent?`, `private?`. `items.create_in` with the source key
  `items.source_key(api_requests.CHANNEL, api_requests.message_id(key_id, value), 0)`, which `used_in` finds.
- `private: true` without `see_private`: `actions.check_private_change` with the column name `is_private`, 403.

Cases: a plain item; every field; a blank title, 422; an archived project, 404; a `--private` key uses a private-only
category; a hidden or another user's category and project, 404; `private`
without the permission, 403 and nothing stored; the same key twice, one item; its row removed, 409 `key_reused`; an
empty body on a `POST` that needs fields, 422; two empty bodies and `{}` have one hash.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_create.py tests/test_api_writes.py tests/test_api_done.py tests/test_api_drop.py tests/test_api_write_acceptance.py`.

## Step 2: adding a line to a note `[inline: worker unavailable]`

Files: `src/brain/items.py`, `tests/test_items_edit.py`.

- `items.add_note_in(conn, user_id, item_id, at, line)`: locks the item, reads the note, writes `note + "\n" + line`
  (the line alone with no note) through `edit_in`. A blank line, or a result over `MAX_TEXT`, is a `ValueError`.

Cases: with and without a note; blank; a result of `MAX_TEXT` accepted and one longer refused, the note unchanged;
another user's item, `NotFound`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_items_edit.py tests/test_items_create.py`.

## Step 3: `PATCH /v1/items/{id}` `[inline: worker unavailable]`

Files: `src/brain/api/edit.py`, `tests/test_api_edit.py` (new).

- Body: `version`, `title?`, `note?`, `add_note?`, `category_id?`, `project_id?`, `urgent?`, `private?`. Only the fields
  sent are changed (`model_fields_set`); none, or `note` with `add_note`, is 422. `title`, `urgent` and `private` take
  no `null`.
- `category_id`, `project_id`: an id through `actions.give_in` with `see_private`; `null` through
  `actions.take_away_in` of the one held. `private` sent without `see_private`: `check_private_change` with `is_private`,
  403, before anything changes.

Cases: each field; `null` for note, category, project; a blank note, 422; all in one request or none when one is
refused; an archived project, 404; `private` either way without the permission, 403; an old version, 409 `stale`; a done
and a dropped item, 409 `not_open`; a private item, 404; R14: a rename marks the sent message; the same key twice adds
one line.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_edit.py`.

## Step 4: dates `[inline: worker unavailable]`

Files: `src/brain/actions.py`, `src/brain/api/edit.py`, `tests/test_api_dates.py` (new), `tests/test_actions.py`.

- `PUT /v1/items/{id}/dates`: `version`, `role`, `day`. `actions.set_day_in`.
- `DELETE`: `version`, `role`. `actions.remove_day_in`: False, with nothing written, when the role is not in
  `dates_of`; else `items.set_date_in` with None.

Cases: a new role; moving the driving date; an hour and a range are kept; a role above the repeating one, 422; removing
the repeating role, 422; removing a role the item has not, 200 with the version and the next reminder unchanged; an unknown role, 422; a day out of range, 422.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_dates.py tests/test_actions.py tests/test_api_write_acceptance.py`.

## Step 5: people `[inline: worker unavailable]`

Files: `src/brain/api/edit.py`, `tests/test_api_item_people.py` (new).

- `PUT /v1/items/{id}/people`: `version`, `person_id`, `role`. `actions.give_in` with the field `person_<role>`.
- `DELETE`: the same body. A person not in `actions.held_entries` of the field: 200, nothing written; then
  `actions.is_fixed` is 409 `fixed`; else `actions.take_away_in`.
- The id is checked with `require_visible_entry_in` in both.

Cases: each role; the counterparty of a money item is replaced; removing it, 409; removing the last `with` person ends
turns; held money for a person who already has some, 409 `held_open` with `item_id`, null when private; a person only
private items use, 404 in both; an archived one, `PUT` 404.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_item_people.py tests/test_actions.py tests/test_api_write_acceptance.py`.

## Step 6: links `[inline: worker unavailable]`

Files: `src/brain/actions.py`, `src/brain/api/edit.py`, `tests/test_api_links.py` (new), `tests/test_actions.py`.

- `actions.link_in(conn, user_id, item_id, at, other_id)`: an existing link writes nothing; a new one needs the other
  item open and not held money (`ValueError`), then `items.link_in`. `view_taps` is not changed: its menu offers only
  such items.
- `actions.unlink_in`: False, with nothing written, when not linked; else `items.unlink_in`.
- `actions.changing_item` marks `{item_id, other_id} - {None}` in its one `mark_stale` call (never a second call:
  `outbox` rows are locked in id order).
- `PUT` and `DELETE /v1/items/{id}/links`: `version`, `item_id`. `changing_item(other_id=...)`.

Cases: link and unlink; twice, nothing new, version unchanged; itself, 422; a done and a held target, 422; a private target, 404 in both;
both messages marked.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_links.py tests/test_actions.py tests/test_view_taps.py tests/test_api_write_acceptance.py`.

## Step 7: waiting for another item `[inline: worker unavailable]`

Files: `src/brain/api/edit.py`, `tests/test_api_waits.py` (new).

- `PUT /v1/items/{id}/waits-for`: `version`, `item_id` (null stops). `changing_item(waits=True, other_id=...)`, then
  `follow_up.set_wait_in`.

Cases: set, stop, the same again keeps the first instant; itself and a cycle, 422; a cycle through a private item, 422
without naming it; a done target, 422; a private target, 404.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_waits.py tests/test_api_write_acceptance.py`.

## Step 8: pace, repeat, ignored reminders, turns `[inline: worker unavailable]`

Files: `src/brain/follow_up.py`, `src/brain/api/shapes.py`, `src/brain/api/edit.py`, `tests/test_api_rhythm.py`
(new), `tests/test_api_item.py`.

- `pace`: `version`, `every`, `unit` (both null: the default). `follow_up.set_pace_in`.
- `repeat`: `version`, `every`, `unit`, `from` (`date`, `done`), `up_to?`; `every` and `unit` null end it.
  `from` is required whenever `every` is set; `from` or `up_to` with a null `every` is 422. `set_repeat_in`.
- `Rhythm.repeat` and `shapes.rhythm` gain `from`, so that a repeat read and sent back stays the same kind.
- `on-ignore`: `version`, `on_ignore` (null: ask). `set_on_ignore_in`.
- `turns`: `version`, `days` (null ends). `actions.set_turn_days_in`.

Cases: set and clear each; bad values, 422; a repeat from `done` on a money item, 422; turns with nobody, 422; the same
length again keeps whose turn it is; `GET /items/{id}` shows each.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_rhythm.py tests/test_api_item.py tests/test_follow_up_snooze.py tests/test_api_write_acceptance.py`.

## Step 9: moment and needs home `[inline: worker unavailable]`

Files: `src/brain/api/edit.py`, `tests/test_api_moment.py` (new).

- `PUT /v1/items/{id}/moment`: `version`, `moment` (null clears). `availability.set_moment_in`.
- `PUT /v1/items/{id}/needs-home`: `version`, `needs_home` (true, false, null). `actions.set_pause_choice_in`.

Cases: each value; an unknown moment and a text for a boolean, 422; the same choice keeps a confirmed trip pause.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_moment.py tests/test_api_write_acceptance.py`.

## Step 10: the money record `[inline: worker unavailable]`

Files: `src/brain/money_actions.py`, `src/brain/api/money.py`, `tests/test_api_money_record.py` (new).

- `money_actions.put_record_in(conn, user_id, item_id, at, direction, currency, amounts)`: with no record
  `ledger.set_money_in`. With one: a change of both goes through one `set_money_in(direction, currency)` (two steps
  would check the held pair in the old currency); of one alone through `change_direction_in` or
  `change_currency_in`. Then each amount of `amounts` that `fields_in` takes through `set_field_in`, else
  `Refused("field_not_taken")`.
- The route maps `total` to `agreed_total` and `usual` to `usual_amount` (`callbacks.FIELDS`).
- `PUT /v1/items/{id}/money`: `version`, `direction`, `currency?`, `total?`, `usual?` (absent keeps, null clears).
- `DELETE`: `version`. No record: 409 `no_money`; entries (`ledger.changeable_in` not removable): 409 `has_entries`;
  else `remove_money_in`.

Cases: a new record with the default currency; a change of currency with only a principal; a change of direction with
any live entry, 422 and nothing changed; both with no live entry; a total on an advance, on a debt 409; a usual amount on a repeating bill; held money for a
person who has some, 409 `held_open`; `DELETE` each way.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_money_record.py tests/test_money_actions.py tests/test_api_write_acceptance.py`.

## Step 11: paying above the balance, out of the bot `[inline: worker unavailable]`

Files: `src/brain/money_actions.py`, `src/brain/view_money.py`, `src/brain/view_money_text.py`,
`tests/test_money_actions.py`.

- Move the writing part of `view_money._pay_above` to `money_actions.pay_above_in(conn, user_id, item_id, at,
  entry_type, amount, revision, raising, request_key)`: the item open (`NotOpen`), the revision the one seen
  (`BalanceChanged`), the amount above what is left, raising only a `repayment`, else what is left is recorded
  (`ValueError` otherwise). It returns the `ledger.Recorded`.
- Only `repayment`, `write_off` and `adjustment_down` may be above the balance (`ValueError`): today only the bot's
  button parser says so. The set moves to `money_actions`, and `view_money_text.ABOVE_TYPES` is built from it.
- `view_money._pay_above` keeps its repeat check and its words, and calls it.

Cases: raise; the rest; `principal` and `adjustment_up` refused; each refusal writes nothing. The bot's money tests pass unchanged.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_money_actions.py tests/test_view_money.py tests/test_view_answers.py`.

## Step 12: `POST /v1/items/{id}/entries` `[inline: worker unavailable]`

Files: `src/brain/api/money.py`, `tests/test_api_entries.py` (new).

- Body: `version`, `type`, `amount`, `currency?`, `occurred_on?`, `above?` (`raise`, `rest`), `seen?`.
  `above` and `seen` go together, and neither with `currency` or `occurred_on` (422).
- A type not in `ledger.entry_types_in`: 409 `not_taken`. Without `above`, `ledger.record_in`; with it,
  `money_actions.pay_above_in`. The request key is `api_requests.derived_key`.
- Answer: `entry_id` and `completion_id` (null when nothing closed; `undo-done` needs it), from the `Recorded`,
  both stored in the result.

Cases: each type of a debt; the first principal; a repeating bill, 409; above the balance, 409 `above_balance`, then
each way; `principal` and `adjustment_up` with `above`, 422 and nothing written; a payment that settles gives
`completion_id`; an old `seen`, 409; a day after today, 422; a done item, 409; the same key twice, one entry (two for a raise);
a private item, 404; the message marked.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_entries.py tests/test_api_write_acceptance.py`.

## Step 13: `POST /v1/entries/{id}/reverse` `[inline: worker unavailable]`

Files: `src/brain/ledger.py`, `src/brain/money_actions.py`, `src/brain/api/money.py`, `tests/test_api_reverse.py`
(new), `tests/test_money_actions.py`.

- `ledger.item_of_entry_in(conn, user_id, entry_id)`: `NotFound` when there is none; `reverse_in` uses it.
- Body: `version`. `changing_item` of that item, then `money_actions.reverse_shown_in` with `see_private`. No
  `require_open`: a reversal opens an item its entry closed.
- `reverse_shown_in` returns the `ledger.Recorded`, which it drops today.
- Answer: the item's `id`, `version`, and `entry_id` of the reversal.

Cases: an open item; one closed by the payment, open again; closed otherwise, 409 `not_reversible`; twice with new keys,
409 `already_reversed`; the same key twice, one reversal; a reversal's id, 404; above the balance, 409; a private
item's entry, another user's, 404; reopening held money while another item holds it, 409 `held_open` with `item_id`
null when private.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_reverse.py tests/test_ledger_entries.py tests/test_ledger_close.py tests/test_money_actions.py tests/test_api_write_acceptance.py`.

## Step 14: `POST /v1/money/held` `[inline: worker unavailable]`

Files: `src/brain/money_actions.py`, `src/brain/answers.py`, `src/brain/api/money.py`, `tests/test_api_held.py`
(new).

- Body: `person_id` or `person` (a name), exactly one; `choice?` (a person's id) with a name.
- A name: `lists.take_in` with `see_private`. An id: `lists.take_turns_adding`, `require_visible_entry_in`, then
  `restore_in`, as a tap in the bot (`answers.pick_held`).
- The title (`money.held_title` with the person's name) moves from `answers._held_view` to a plain function of
  `money_actions` that both call, so `api` imports no Telegram text module. The `texts.declare` of
  `money.held_title` moves with it from `view_money_text`, which `api` never imports (a test in one process would
  not show it). Then `held_item_in` with the source key of
  step 1.
- None from it: `Refused("not_open")`, and nothing that was added or restored stays.
- Answer: `id`, `version`. No entry: the amount goes through step 12.

Cases: a new name; a person with held money, their item; an archived one restored; several people, 409, then `choice`;
a private holder, 409 with `item_id` null and nothing added; a name only hidden people have, 422; the same key twice;
its row removed after it made an item, 409 `key_reused`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_held.py tests/test_view_money.py tests/test_view_answers.py tests/test_money_screens.py tests/test_api_write_acceptance.py`.

## Step 15: adding a category, project or person `[inline: worker unavailable]`

Files: `src/brain/api/lists.py`, `tests/test_api_lists_write.py` (new).

- `POST /v1/categories`, `/projects`, `/people`: `name`, and `choice?` for people. `lists.take_in` with `see_private`.
- Answer: `id`. `render` calls `require_visible_entry_in`, so an entry only private items use by then is 404.

Cases: new; existing, the same id; archived, restored; several people, 409 then `choice`; a name only private items
use, 422 with no id, an archived project included; a blank or too long name, 422; the same key twice.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_lists_write.py tests/test_api_lists.py tests/test_api_write_acceptance.py`.

## Step 16: removing and restoring them `[inline: worker unavailable]`

Files: `src/brain/api/lists.py`, `src/brain/lists.py`, `tests/test_api_lists_write.py`, `tests/test_lists.py`.

- `DELETE /v1/categories/{id}`, `/projects/{id}`, `/people/{id}`; `POST /v1/projects/{id}/restore`,
  `/people/{id}/restore`. `require_visible_entry_in` first, then `remove_category_in`, `archive_in` or `restore_in`.
- Answer: `{"id"}` from the path, with no visibility check on a repeat: a removed entry is gone.
- `remove_category_in` with `at` marks the sent messages of its items (`outbox_store.mark_stale`, after its locks).

Cases: each; archived twice keeps the date; a removed category leaves its items with new versions and marked messages;
a hidden or another user's id, 404; a repeat with the same key after the removal, 200.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_lists_write.py tests/test_lists.py tests/test_api_write_acceptance.py`.

## Step 17: the acceptance tests `[inline: worker unavailable]`

Files: `tests/test_api_write_acceptance.py`.

- The table's test reads every `post`, `put`, `patch` and `delete` of `app.openapi()`, not only `post`.
- For each new route, without `see_private`: a private id in the path or the body gives 404 and writes nothing, and no
  answer or refusal holds a private id or word of `private_data` (R4).
- R3: another user's ids, 404. R6 and R7: no `Idempotency-Key`, 422; one key with another body, 409; twice, one effect.
- R14: a rename after the reminder was sent: the next sender run edits the message.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_write_acceptance.py tests/test_api_acceptance.py`.

## Step 18: the README and the roadmap note `[inline: worker unavailable]`

Files: `README.md`, `docs/plan-r1.md`.

- One `curl` each to create, `PATCH` and record a payment, and a line: `PUT`, `PATCH` and `DELETE` take the same
  headers as `POST`.
- `plan-r1.md`: the note about old `failed` outbox rows is settled: they stay, with no endpoint (spec D5).

Test: `bash scripts/pg.sh uv run pytest -q tests/test_deploy_script.py`.

## Finish

- Full review with the security auditor (writes, input, money, private items), then `bash scripts/check.sh` and the
  whole suite in the background (about 25 minutes).
- Mark 10d done in `plan-r1-api.md` and update the project memory.
- Owner then: edit and record through it from a script, on a disposable copy with no real data.
