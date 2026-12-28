# Plan: R1 phase 10e, settings, week and trips

Phase 10e of `docs/plan-r1-api.md`, the last of the API. Spec: `docs/spec-api.md` sections 4, 5 and 6.4. Branch:
`feat/r1-api-settings`. Acceptance: R4 (trip review).

At the end a key can read and change the settings the bot shows, the time zone, the week, days off and trips, and
choose what a trip pauses. The two faults of `docs/plan-r1.md` are fixed first.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. A step runs its own tests only; the whole suite runs at the finish.
- Data is invented; the repository is public. No `now()` in SQL.
- An endpoint calls an operation; a rule lives in a plain module, never only in `api` or a Telegram module.
- Logs never hold a key, a body, a query string, a title, a name or an `Idempotency-Key`.
- `uv run ruff check` and `ruff format --check` pass on the changed files.
- The Telegram tests pass unchanged; steps 1 to 3 also add to them.
- A step that adds a write route adds its row to `ROUTES` of `tests/test_api_write_acceptance.py`, with whatever its
  R3 and R5 cases need, and runs that file too.
- A step that adds a `GET` route adds its row in `tests/test_api_acceptance.py` and runs that file too. A route with a
  private side goes in `REQUESTS`; one without (settings, week, the trip list) goes in a second table,
  `PUBLIC_REQUESTS`, because the privacy test ends in `assert seen`. `test_every_read_is_in_the_table` compares against
  both.
- A repeated write answers the stored ids without looking whether the thing is still there, as `api/lists.py` does.
- Every write goes through `writes.once`, so it needs `Idempotency-Key`. An empty body means `{}`.

## Decisions made in this plan

**Owner: change any of them here before `/next`.**

| Choice | Value |
|---|---|
| Trip review | `GET /v1/trips/{id}`, **an endpoint the spec's section 6 does not list** ("ask first"): the trip and one paged list of items, each with its part (`due_inside`, `paused`, `continues`), as the bot pages them |
| Choosing in a review | the existing `PUT /items/{id}/needs-home`, with two new optional fields, `trip_id` and `confirm_day` (the day the 409 named) |
| Week version | a hash of the week blocks, computed when read, so no new column or table. Days off and trips do not change it, and they have no version |
| `PUT /week/{kind}` | the whole set of that kind; an empty list removes the kind. Weekdays are 1 (Monday) to 7, times `"HH:MM"` |
| `GET /week` | the version, all blocks, the days off and worked not over yet (paged), the next holiday, the years with no holiday rows. Trips are in `GET /trips` |
| A day or trip that is over | 422 when written, as the bot refuses it |
| The same days again | answers the existing day change or trip, as the bot |
| `DELETE` of a day change or trip that is not there | 404 (the parts of an item answer 200: these are things of their own) |
| A trip that ended | not listed; `GET`, `PATCH` and `DELETE` answer 404 |
| A request repeated after it was forgotten (`request_keep_days`) | runs again: an added day or trip answers the existing one, a removal is 404; a `PUT` of a setting, the zone or the week, or a `PATCH` of a trip, is applied again (the week still needs its version) |
| A trip removed by the API while the bot is sending «Cambiar fechas…» | accepted: the question stays in the chat and an answer to it is read as a new capture |
| Trip name and day note | stored but the bot never writes them: not in the API |
| `GET /settings` | the time zone and every setting the bot shows, not paged |
| Setting values | JSON of the setting's own type, never converted: `"5"` is no number, and the currency is in capitals |
| `PUT /timezone` | a zone name such as `America/Lima`; the bot's city names are not taken |

## Step 1: week buttons lock before reading `[inline: worker unavailable]`

Files: `src/brain/week_taps.py`, `tests/test_week_settings.py`.

- `_save_hours` and `_drop_days` call `follow_up_store.schedule_lock` before they read the kept blocks.
- Test, for each: connection A holds the lock and has changed another weekday, not committed; the tap runs in a thread
  and waits; A commits. Both changes are there. Before the fix A's is lost.
- Template for the two connections: `test_two_replacements_at_once_leave_one_date` in `tests/test_items_edit.py`.

Test: `uv run pytest tests/test_week_settings.py -q`

## Step 2: «Cambiar fechas…» locks in the order of removing a trip `[inline: worker unavailable]`

Files: `src/brain/prompts.py`, `src/brain/answers.py`, `tests/test_trip_screens.py`.

- The order becomes schedule, then `bot_prompt` row. `prompts` gains a read of a message's prompt kind with no lock;
  `answers.reply` takes `follow_up_store.schedule_lock` before `find_in` when the kind is `trip_days`.
- Test: connection A holds the schedule lock; the reply runs in a thread and waits; A removes the trip and commits.
  No deadlock: A succeeds and the reply ends as a reply to no question does. Before the fix one of them is a deadlock. Same template as step 1.
- `reply` is the only path that holds a `trip_days` row before the schedule lock (`pick_held` locks `new_name`, the
  other readers `handled` rows).

Test: `uv run pytest tests/test_trip_screens.py -q`

## Step 3: shared rules `[inline: worker unavailable]`

Files: `src/brain/availability.py`, `src/brain/week_taps.py`, `src/brain/trip_taps.py`, `src/brain/follow_up_store.py`,
`tests/test_availability_week.py`, `tests/test_operations.py`.

The rules the API needs live here, not in `api`:

- `require_to_come(conn, user_id, at, last_day)`: `ValueError` for a range that is over in the user's zone. The caller
  holds the schedule lock: `days_answer_in` and `trip_taps.answer_in` take `follow_up_store.schedule_lock` first.
  Those two and `move_trip_in` call it instead of their own checks (a day off passes `last_day or first_day`).
- `coming_trip_in(conn, user_id, at, trip_id) -> TripEntry`: `NotFound` if over or missing. `trip_taps._named` uses it.
- `remove_coming_day_in(conn, user_id, at, change_id)`: under the schedule lock, `NotFound` unless the change is not
  over yet, then `remove_day_in`. The bot keeps `remove_day_in`.
- `week_version(blocks) -> str`, pure: SHA-256 hex of the blocks in a fixed order.
- `replace_blocks_in(conn, user_id, at, kind, blocks, version)`: schedule lock, `errors.Stale` unless
  `week_version(calendar_store.blocks_of(...))` is `version`, then `set_blocks_in`.
- `follow_up_store.holidays_listed()`: a public function that returns `_holidays()`. `_holidays` keeps its name and
  cache, because tests replace it.
- `tests/test_operations.py` `INSIDE` gains `coming_trip_in`, `remove_coming_day_in` and `replace_blocks_in`.
- Cases: today's last day passes, yesterday's raises; an over or missing trip and day: `NotFound`; the version is the
  same for the same blocks in any order, differs after a change of kind, weekdays or hour, returns when the change is
  undone, and differs between an empty kind and a full one; a stale version writes nothing.

Test: `uv run pytest tests/test_availability_week.py tests/test_week_settings.py tests/test_trip_screens.py tests/test_availability_days.py tests/test_operations.py -q`

## Step 4: `GET /v1/settings` `[inline: worker unavailable]`

Files: `src/brain/shown_settings.py` (new), `src/brain/screen_text.py`, `src/brain/screens.py`,
`src/brain/api/preferences.py` (new; `api/settings.py` is the configuration), `src/brain/api/app.py`,
`tests/test_api_preferences.py` (new), `tests/test_api_acceptance.py`.

- `SETTING_KEYS`, `PAGE_SIZE_KEY` and the declaration of `list_page_size` (with its limits) move to `shown_settings`; `screen_text` and
  `screens` import them and keep their names, which tests use.

- `{"timezone", "settings": [{"key", "kind", "value", "default"}]}`, in the order of `shown_settings.SETTING_KEYS`.
- The module imports whatever declares those keys and subscribes to them.
- Cases: every key of `SETTING_KEYS` is answered, also in a fresh interpreter that imports only `brain.api.app`; no
  backup setting; a changed value shows with its default; another user's changes do not show; no key: 401.

Test: `uv run pytest tests/test_api_preferences.py tests/test_api_acceptance.py tests/test_screen_text.py tests/test_screens.py tests/test_week_settings.py tests/test_settings_screen.py -q`

## Step 5: `PUT` and `DELETE /v1/settings/{key}` `[inline: worker unavailable]`

Files: `src/brain/api/preferences.py`, `tests/test_api_preferences.py`, `tests/test_api_write_acceptance.py`.

- `PUT` body `{"value": ...}` to `registry.set_value_in`; `DELETE` to `reset_in`. Both answer the setting as in step 4.
- Cases: an int, a bool and a string are stored; a value of another type, one out of range and lowercase currency: 422,
  nothing stored; an unknown or backup key: 404; `DELETE` of a setting never changed: 200 with the default; a change to
  `due_lead_days` moves an item's next reminder.

Test: `uv run pytest tests/test_api_preferences.py tests/test_api_write_acceptance.py -q`

## Step 6: `PUT /v1/timezone` `[inline: worker unavailable]`

Files: `src/brain/api/preferences.py`, `tests/test_api_preferences.py`, `tests/test_api_write_acceptance.py`.

- Body `{"name"}` to `accounts.set_timezone_in`; answers `{"timezone"}`.
- Cases: a real zone is stored and `GET /settings` shows it; `localtime`, `CET`, a city («Lima») and an empty name:
  422, nothing stored; a repeat after the zone was changed in Telegram leaves the newer zone (`stored()` of the write
  test does not see `app_user`); another user's zone is unchanged.

Test: `uv run pytest tests/test_api_preferences.py tests/test_api_write_acceptance.py -q`

## Step 7: `GET /v1/week` `[inline: worker unavailable]`

Files: `src/brain/api/week.py` (new), `src/brain/api/shapes.py`, `src/brain/api/app.py`, `tests/test_api_week.py` (new),
`tests/test_api_acceptance.py`.

- `{"version", "blocks": [{"kind", "weekdays", "starts", "ends"}], "days": [{"id", "kind", "first_day", "last_day"}],
  "next_holiday": {"day", "name"} | null, "missing_years": [], "total", "limit", "offset"}`. No schedule lock: one
  `week_in`, and the version is `week_version(week.blocks)`. `limit`, `offset` and `total` are of the days, as the
  other lists (`api/shapes.py`).
- Cases: the preset week; a day change that is over is absent; paging; another user's week is not seen; with
  `_holidays` patched to one coming holiday it is `next_holiday` and its year is not in `missing_years`; a past one is
  not `next_holiday`.

Test: `uv run pytest tests/test_api_week.py tests/test_api_acceptance.py -q`

## Step 8: `PUT /v1/week/{kind}` `[inline: worker unavailable]`

Files: `src/brain/api/week.py`, `tests/test_api_week.py`, `tests/test_api_write_acceptance.py`.

- Body `{"version", "blocks": [{"weekdays", "starts", "ends"}]}`, to `replace_blocks_in` (409 `stale`). Answers
  `{"version", "blocks"}`, read fresh by `render`, so a retry shows all the blocks, as `GET /week`.
- A time must match `([01][0-9]|2[0-3]):[0-5][0-9]` in full.
- Cases: the set replaces the kind and the others stay; an empty list removes it; a version from before a change made
  in Telegram: 409, nothing changes; the same request repeated: the first answer; one weekday twice, weekday 0 or 8,
  equal start and end, `"9:00"`, `"0900"`, `"24:00"`, seconds or a zone, no minute awake: 422; an unknown kind: 404.

Test: `uv run pytest tests/test_api_week.py tests/test_api_write_acceptance.py -q`

## Step 9: `POST /v1/days-off` and `DELETE /v1/days-off/{id}` `[inline: worker unavailable]`

Files: `src/brain/api/week.py`, `tests/test_api_week.py`, `tests/test_api_write_acceptance.py`.

- Body `{"kind": "off" | "work", "first_day", "last_day"?}`; schedule lock, `require_to_come`, `add_day_in`; answers
  `{"id"}`. `DELETE` calls `remove_coming_day_in` and answers `{"id"}`.
- Cases: one day and a range; the same again answers the same id; over, ending before it starts, another kind: 422;
  another user's id, an unknown one and one that is over: 404; a repeat of the `DELETE` with its key answers 200.
- Add the `DELETE` to the hand-written R3 attempts of the write test, for `owner == "another"` only, on a coming day
  of that user.

Test: `uv run pytest tests/test_api_week.py tests/test_api_write_acceptance.py -q`

## Step 10: `GET /v1/trips` and `GET /v1/trips/{id}` `[inline: worker unavailable]`

Files: `src/brain/api/trips.py` (new), `src/brain/api/shapes.py`, `src/brain/api/app.py`, `tests/test_api_trips.py`
(new), `tests/test_api_acceptance.py`.

- The list: coming trips, `{"id", "first_day", "last_day"}`, paged as the other lists.
- One trip, `/v1/trips/{trip_id}`: the same three, `"items": [{"part", "item_id", "title", "due": {"first", "last"} | null}]` from
  `review_in(see_private=who.see_private)`, `due_inside`, then `paused`, then `continues`, paged.
- Cases: the order and paging; a private item is absent and uncounted for a key without `see_private`, present with
  it; an ended, unknown or another user's trip: 404.

- `trips` goes in `PUBLIC_REQUESTS`, `trips/{trip_id}` in `REQUESTS`. The privacy test makes a coming trip over
  `private_data` and passes its id to `format`: every open item is listed in one of the three parts.
- `test_each_key_reads_its_own_users_rows_only` adds a coming trip for each user, fills `{trip_id}` with the user's
  own, and expects 404 for the other's.
- One trip is `coming_trip_in`, then `review_in`.

Test: `uv run pytest tests/test_api_trips.py tests/test_api_acceptance.py -q`

## Step 11: `POST /v1/trips` `[inline: worker unavailable]`

Files: `src/brain/api/trips.py`, `tests/test_api_trips.py`, `tests/test_api_write_acceptance.py`.

- Body `{"first_day", "last_day"}`; schedule lock, `require_to_come`, `add_trip_in`; answers `{"id"}`.
- Cases: added; the same days answer the same id; overlapping other days are a second trip; over or ending before it
  starts: 422.

Test: `uv run pytest tests/test_api_trips.py tests/test_api_write_acceptance.py -q`

## Step 12: `PATCH` and `DELETE /v1/trips/{id}` `[inline: worker unavailable]`

Files: `src/brain/api/trips.py`, `tests/test_api_trips.py`, `tests/test_api_write_acceptance.py`.

- `PATCH` body `{"first_day", "last_day"}`, both required, to `move_trip_in`. `DELETE`: schedule lock,
  `coming_trip_in`, `remove_trip_in`. Both answer `{"id"}`.
- Add both to the hand-written R3 attempts of the write test, for `owner == "another"` only, on a coming trip of that
  user.
- Cases: moved; onto another coming trip's days, or to days that are over: 422; ended or unknown: 404; a removed trip
  takes its open «Cambiar fechas…» question with it.

Test: `uv run pytest tests/test_api_trips.py tests/test_api_write_acceptance.py -q`

## Step 13: a choice in a trip's review `[inline: worker unavailable]`

Files: `src/brain/api/edit.py`, `src/brain/api/writes.py`, `src/brain/actions.py`, `src/brain/trip_taps.py`,
`tests/test_api_moment.py`.

- `NeedsHome` gains `trip_id: UUID | None` and `confirm_day: date | None`. A validator refuses `confirm_day` with no
  `trip_id` (422): `set_pause_choice_in` writes nothing when the value is unchanged, so it would answer 200.
- With a `trip_id`, `change_open` takes `schedule=True` for `changing_item` (the schedule lock comes before the
  item's), and the body calls a new `actions.set_trip_choice_in`: `set_needs_home_in` with the trip; on
  `NeedsConfirmation`, again with `confirm=True` only if `confirm_day` is the due's last day, as the bot's «Pausar»
  does, else it is raised. Without a `trip_id`, as now.
- That is one rule with one home: `trip_taps._set_home` calls `set_trip_choice_in` too, after taking the schedule lock
  and then the item's (its caller holds both), and draws the question on `NeedsConfirmation`.
- Cases: a dated item with no `confirm_day`, or another day: 409 `needs_confirmation` with `due`, nothing stored; with
  the due's last day, paused and the review shows it; an undated one and `false` need none; an unknown or another
  user's trip: 404; an ended one: 422; a private item and a key without `see_private`: 404; a sent message is edited.

Test: `uv run pytest tests/test_api_moment.py tests/test_api_write_acceptance.py tests/test_trip_screens.py -q`

## Step 14: documents `[inline: worker unavailable]`

Files: `README.md`, `docs/spec-api.md`, `docs/plan-r1.md`.

- README «Use the API»: short examples that set a setting, read the week and write it back with its version, add a day
  off and add a trip.
- `spec-api.md` section 6.4: the row of `GET /trips/{id}` and the two fields of `needs-home`.
- `docs/plan-r1.md`: the note about the two faults says they are fixed.

Test: `uv run pytest tests/test_api_acceptance.py -q`
