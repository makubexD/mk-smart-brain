# Plan: R1 phase 10, the REST API

Roadmap of phase 10 of `docs/plan-r1.md`. Spec: `docs/spec-api.md`, approved 2026-12-27. This file only orders the
work. Each phase gets its own step plan when it starts, one branch and one pull request.

## Phases

The spec's section 6 groups, in its order. A phase is finished when its acceptance IDs (spec section 9) pass through
the API. An ID that names reads or changes of several phases is checked again by each of them.

| Phase | Plan file | Spec section 6 | Acceptance | Branch |
|---|---|---|---|---|
| 10a Groundwork (done 2026-12-27) | `plan-r1-api-groundwork.md` | the first group | none of its own: the bot's tests pass unchanged, with those of the new plain modules | `feat/r1-api` |
| 10b Keys, process, reading (done 2026-12-27) | `plan-r1-api-reading.md` | the second | R1-R3, R4 (reads), R10, R11, R12, R13 | `feat/r1-api-reading` |
| 10c Capture, done, snooze (done 2026-12-27) | `plan-r1-api-capture.md` | the third | R4 (capture), R5-R9 | `feat/r1-api-capture` |
| 10d Editing and money (done 2026-12-27) | `plan-r1-api-editing.md` | the fourth | R4 (writes), R14 | `feat/r1-api-editing` |
| 10e Settings, week, trips (done 2026-12-27) | `plan-r1-api-settings.md` | the fifth | R4 (trip review) | `feat/r1-api-settings` |

## Notes for the phase plans

- **10b.** FastAPI and `uvicorn` are the only new dependencies (spec D1). `resolve_api_key` is the approved pre-login
  function. `views.get` leaves `overdue` empty: the item view works it out with `views.is_overdue`. `views.listing` has
  no default limit: the API always passes one. An item view's unlinked mentions read every open item: measure it with
  seeded data before exposing it. Add the `ping_api` row to `docs/spec-operations.md` section 5.
- **10b, private items.** Every read goes through the `see_private` value 10a adds; an item id in a path is checked
  with it in the same transaction.
- **10c and 10d, private items on writes.** `ledger.done`, `undo_done`, `undo_drop`, `record`, `reverse` and the
  `items` and `follow_up` setters take no `see_private`: call their `_in` forms inside
  `actions.changing_item(see_private=False)`. Call `lists.require_visible_entry_in` before `archive_in`, `restore_in`
  and `remove_category_in`.
- **10c.** The `Idempotency-Key` length limit is derived from what gets prefixed to it (`api:<key id>:`, the
  `:<position>` of a source key, `rest:`, `ledger:`, `:up`) so that the longest stored key still passes `_check_key`
  and `check_text(..., MAX_NAME)`. Writes go through `actions.changing_item` (10a), except capture
  parts, which keep `confirm_part_in`'s own lock order.
- **10c, repeated removal.** A retried `remove_part` of a person, project or category part is `NotFound` once only
  private items use the entry: decide whether that breaks the repeat promise of spec section 4.
- **10d.** A private field in a request goes through `actions.check_private_change`, and every
  person, project or category id through `lists.require_visible_entry_in`. Old `failed` outbox rows stay,
  with no endpoint (spec D5): the note about them in `plan-r1.md` is settled.
- **10e.** First fix the two faults of `plan-r1.md`: `week_taps` reads the kept blocks before `set_blocks_in` takes the
  schedule lock; an answer to «Cambiar fechas…» locks its `bot_prompt` row before the schedule lock, the reverse of
  `remove_trip_in` (the lock order was not traced by the spec's reviewer: check it first). The week version is added
  here.

## What the owner does

| When | Task |
|---|---|
| 10b finished | Try it with Home Assistant and a script, on the installed app or a disposable copy with no real data |
| 10c finished | Try a capture, a done and a snooze the same way, on the same kind of copy |
