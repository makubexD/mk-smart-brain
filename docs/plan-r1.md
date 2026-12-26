# Plan: R1 roadmap

R1 of `docs/spec-roadmap.md`: enter things in plain Spanish or with buttons, and be reminded until done, in Telegram,
with no AI. The specs are the requirements; this file only orders the work. Each phase gets its own step plan,
`docs/plan-r1-<phase>.md`, written when the phase starts.

## Scope of R1

- **One operations layer in Python.** Every operation is a function taking plain values; commands and buttons call it.
- **A REST API comes last** (phase 10, owner 2026-12-22), with a key per user, over the same functions. An MCP server
  for AI tools is after R1. A public address is still R2, so only apps on the home machine or network reach the API.
- Owner only. No export, WhatsApp, proof files, search or screens.

## Engineering choices

| Choice | Value |
|---|---|
| Language | Python 3.14, `uv`, package `brain` under `src/` |
| Database | PostgreSQL 17, `psycopg` 3, synchronous, no ORM |
| Migrations | numbered SQL files in `src/brain/migrations/`, our own runner, applied as `owner` |
| Telegram | plain Bot API calls with `httpx`, so an update is confirmed only after it is handled |
| Dates | our own rules; the words are in `src/brain/rules/es.toml` (`capture`) |
| Time | no code outside `brain/clock.py` asks for the current time; SQL never calls `now()` |
| Tests | `bash scripts/pg.sh uv run pytest -q <paths>`: a disposable PostgreSQL per run |
| CI | GitHub Actions runs the same command on every pull request |

## Phases

Order follows the module dependencies. Acceptance IDs are those of each module's spec; a phase is finished when its
IDs pass. `items` and `operations` both use B numbers, so they are named with the module.

| Phase | Plan file | Spec | Acceptance |
|---|---|---|---|
| 1 Foundation and accounts (done 2026-12-22) | `plan-r1-foundation.md` | `spec-accounts.md` | accounts A1-A7, A11-A13, A15-A17; operations B4, B12 |
| 2 Items (done 2026-12-23) | `plan-r1-items.md` | `spec-items.md` | items B1-B6 (one-off), B8-B16, B18 |
| 3 Ledger (done 2026-12-23) | `plan-r1-ledger.md` | `spec-ledger.md` | M1-M15, M17-M22 |
| 4 Availability (done 2026-12-23) | `plan-r1-availability.md` | `spec-availability.md` | V1-V19 |
| 5 Follow-up (done 2026-12-23) | `plan-r1-follow-up.md` | `spec-follow-up.md` | N1-N21; items B6 (repeating), B7, B17; M16, M23 |
| 6 Delivery (done 2026-12-24) | `plan-r1-delivery.md` | `spec-delivery.md` | E1-E19, against a fake channel |
| 7 Capture (done 2026-12-24) | `plan-r1-capture.md` | `spec-capture.md` | P1-P25 |
| 8a Telegram bot (done 2026-12-24) | `plan-r1-telegram.md` | `spec-telegram.md` | G1-G6, G8-G13; accounts A10, A14 |
| 8b Telegram questions and swipes (done 2026-12-24) | `plan-r1-telegram-questions.md` | `spec-telegram.md` | G7, G14, G15 |
| 8c Telegram lists and views (done 2026-12-24) | `plan-r1-telegram-screens.md` | `spec-telegram.md` | G16 |
| 8d Telegram item changes (done 2026-12-25) | `plan-r1-telegram-changes.md` | `spec-telegram.md` | section 5: changing from the view |
| 8e Telegram money (done 2026-12-25) | `plan-r1-telegram-money.md` | `spec-telegram.md`, `spec-ledger.md` | money from the view and `/guardado` |
| 8f Telegram settings (done 2026-12-25) | `plan-r1-telegram-settings.md` | `spec-telegram.md`, `spec-availability.md` | `/ajustes`, the week, trips; the 17 examples |
| 9a Operations: knowing it stopped (done 2026-12-25) | `plan-r1-operations.md` | `spec-operations.md` | operations B7, B8; B6 `vivo` and `telegram` |
| 9b Operations: backups and restore (done 2026-12-25) | `plan-r1-operations-backups.md` | `spec-operations.md` | operations B1-B3, B5, B13-B16; B6 `copia` |
| 9c Operations: the backup screen (done 2026-12-26) | `plan-r1-operations-account.md` | `spec-operations.md` | operations B17, B18 |
| 9d Operations: deployment (done 2026-12-26) | `plan-r1-operations-deploy.md` | `spec-operations.md` | section 2, and the notes below that touch deployment |
| 9e Operations: open notes | `plan-r1-operations-notes.md` | | the other notes below left for phase 9 |
| 10 API | `plan-r1-api.md` | `spec-api.md`, written first | defined by that spec |

Not in R1: accounts A8 and A9 (R2), operations B9-B11 (export).

## Work that crosses phases

| Added in | What it changes in earlier code |
|---|---|
| Every phase with a table | adds its rows to `tests/seed.py`, so the isolation tests cover it |
| 2 | creating a user writes the starting categories |
| 3 | `complete_item` and `reopen_item` refuse some calls on money items |
| 4 | creating a user writes the preset week; adds `src/brain/data/holidays/PE.csv` |
| 5 | a change to the week, a day off, a trip, the time zone, a setting (through `registry.on_change`) or an item recomputes `next_fire_at` in the same transaction; creating an item writes its `follow_up` row; done moves repeating dates; repeating items reach `ledger`; creates the `outbox` and `sent_message` tables; adds the `ticker` process |
| 6 | done, drop and snooze void queued messages; adds the `sender` process |
| 8 | adds the `bot` process and the real Telegram channel |
| 9 | adds the `jobs` process, Docker Compose, backups and restore |

Left by phase 6:

- Phase 8's adapter sets `send_timeout` on its calls (rows are locked meanwhile) and returns short codes only, never
  provider text. The `sender` command silences the `psycopg` logger, as `ticker`'s does.
- A changed phone or username does not update the links already sent.
- `failed` lists the oldest 100, and nothing removes a failed row of a done item (phase 9 or 10).
- The gaps of this phase around «ticking yesterday» on a repeating item are closed in 8d: the morning check keeps an
  item whose message was about a later date than the one ticked, and a pending question about that later date goes as a
  reminder. `skip_once` voiding the following date's messages has no real sequence: a skip moves past today and the
  ticker queues only instants that have arrived.
- A morning check is never rebuilt, so locking an item does not take the title out of a link already on it: the phase 8
  adapter shows no links on a check.

Phase 10 starts by writing `docs/spec-api.md` for the owner to review: endpoints, keys, private items, and what the first
integration needs.

## What the owner does

| Needed by | Task |
|---|---|
| Phase 1 start | Merge the documents branch into `main` (a pull request with no checks, so you merge it) |
| Phase 4 finish | Check the 2026 and 2027 national holiday rows against El Peruano |
| Phase 8 | Create the bot with BotFather and put the token in the configuration directory |
| Phase 8 finish | On a real phone: do the bottom buttons survive a question, and does `group_max_items` work |
| Phase 9c finish | On a real phone with your own Google client: the sign-in, the first copy, and a token refreshed a day later |
| Phase 9 | healthchecks.io with three checks; a Google OAuth client published "In production"; an `age` keypair (private key in the password manager and on paper); the home machine set as in `spec-operations.md` section 2 |
| Before real data | Run `create-owner`, then one restore drill with your own key |

## Notes for later phase plans

- The phase 7 capture limits below stay unfixed unless the owner says otherwise.

- Phase 9, from the 8d audit: `views.get_in` reads every open item for unlinked mentions, and the view's menus and
  pickers call it only for people, category, project and links, so one tap scans twice (3.5 s with 1,000 items of long
  notes). Query those directly, or cap the scan.
- Phases 3, 5 and 7, from phase 2: `complete_item` and `reopen_item` are replaced in place (same signature), and a
  request key starting `ledger:` must be refused from anywhere but `ledger`. «Any edit is a response» hooks into
  `items.changing`; write `follow_up` rows and move dates only when `Created.new` or `Done.new` is true. `capture`
  adds parts only when `Created.new` is true, and reuses `lists.normalise`.
- Phase 10, from the phase 2 review: turn ids from requests into `uuid.UUID` before calling an
  operation, or PostgreSQL's error quotes the input. `views.get` leaves `overdue` empty. `views.listing` has no
  default limit. A view's unlinked mentions read every open item: measure it, and index words if it is slow.
- Phase 5, from phase 4: grant `ticker` the due day, and pass `ItemRules` and `clock_time` to the rules (a clock time
  skips the moment check only, so the trip pause still applies to it). Tell the user when `next_allowed` is None.
  Recompute in `availability.changing_schedule`, on `set_moment` and `set_needs_home`, and on `lunch_is_personal` and
  `urgent_at_lunch`.
- Phase 9, from phase 4: report `holidays.missing_years` to the owner; `load_calendar` only logs it.
- Phase 5, from the phase 4 audit: `load_calendar` reads every past day change and trip, and logs a missing year on each
  call. Load only what can still matter, look at the cost of `next_allowed` per item, and keep one user's failure from
  stopping the pass.
- Phase 7, from the phase 4 audit: a `due` clock time near year 1 or 9999 makes `availability.review` raise
  `OverflowError`. Refuse such instants where they are read from text.
- Phase 5: N4 and N5 need `delivered_at`, which only phase 6 writes; the tests set it directly.
- Phase 6: E1, E17 and E19 need buttons; define a channel-neutral message structure that phase 8 words and lays out.
- Phase 7: P25 is the time zone phrase.
- Phase 9, from phase 7, what the rules do not read (each is an item): questions and payments other than the phrases
  under `[about]` (so not «¿cuánto le debo a Ana?»), a day off other than «hoy no trabajo» and «vacaciones …» (not
  «mañana no trabajo»), working hours other than «ahora trabajo de 8 a 5», and cities not listed there.

- Phase 9, from the phase 7 re-review, not fixed (owner, 2026-12-24):
  - A time before a capitalised word or a word ending in -as or -os is lost («a las 3 Carlos va», «a las 9 mientras
    cocino»), «a las 3 mujeres» is read as a time, and «antes de las 3 hermanas» still gives a `due`.
  - `_swap_time` does nothing on «regar cada 2 o 3 días a las 8».
  - «ya pagué la luz, debo 200 soles a Beto» drops all money: a `settled` phrase should only cancel its own clause.
  - «cada día 10 min» and «cada día 2 km» give no repeat, nor does «cada día 1» before a word outside `one_of`.
  - The time is lost on «el 1/20 de cloro» and «llamar 12-5-20» (refused as dates); «el 15-13» and «32/1» keep it.
  - «pagar el lunes 15 200 soles» offers 15200; «pagar 100 soles 12 cuotas» gives no money.
  - A lower-case known name at the start of a money line is not linked («mamá me prestó 50 soles»).
  - Still misread: «cada lunes y cada jueves», «el 28 del mes próximo», «el viernes 15/01», «no es muy urgente», and
    «Ana María me debe» (offers «María» too). Removing «Ana María» from a turn also ends Ana's.
  - «guardé 500 soles más de mamá» also makes an item; «debo ayer 200 soles» offers the direction.
  - A local database that ran the first `0014` keeps the wider grant: recreate it.
- Phase 9, from the phase 3 audit (settled in 9d): set `log_parameter_max_length` and `log_parameter_max_length_on_error` to 0 for
  `app`, so that turning on statement logging does not log amounts.
- Phase 7, from the phase 5 review: an item dated 9999-12-31, or due 0001-01-01, raises `OverflowError` from the
  recompute. Refuse extreme days with the extreme instants.
- Phase 9, from the phase 5 audit (settled in 9d): `ticker` can still read `trip.name`, `day_change.note` (0009) and
  `user_identity.external_id` (0001): narrow those grants to columns. Give the ticker connection `connect_timeout`,
  `statement_timeout` and `lock_timeout`. Mount only `ticker.toml` for it, apart from `config.toml`.

- Phase 9d, from the 9a review (settled in 9d: `telegram` is held back too): `jobs` holds back a failing `vivo` for `stale_minutes` after it starts, but not
  `telegram`, so a problem left in a state file by the previous run can mail a false «down» on restart. Owner to decide.
  State files are 0600: the Compose services run as one user.
- Phase 9d, from the 9b review (settled in 9d: counted from the end of a failed try): `backup_retry_minutes` (30) is counted from the start of a try, and one tool may run for
  `backup_timeout_seconds` (30 minutes), so a stalled upload is retried with no pause. Owner to decide.
- Owner to decide, from the 9b audit: sign each copy so that a forged one is refused before it is loaded.
- Before a second user exists, from the 9a audit: `telegram` fails on any user's blocked bot or stuck rows, so a guest
  could mute the owner's alert. Limit both to the owner.

- Phase 9e, from the 9d review and audit, not fixed:
  - Owner to decide: every process gets all of `state/` (Google token, plain dump, `rclone.conf`). Move the backup's
    files to a folder that only `jobs` and `bot` mount.
  - Nothing tells the owner to update the pinned images: add Dependabot for `docker` and `github-actions`.
  - `init` or `install` with another `BRAIN_HOME` acts on the live project `brain`; a `BRAIN_PROJECT` ending in `-drill`
    is not refused, and a later drill would delete its volume.
  - A missing `download/` also refuses `stop`, `status`, `logs` and `restart`; only `rclone` needs it.
  - The two plain `docker run` calls of `deploy.sh` (`init-config`, `rclone`) lack `--cap-drop ALL` and
    `no-new-privileges`.

## Delivery

Each phase is one branch, `feat/r1-<phase>`, and one pull request; 8a to 8f are six phases (`feat/r1-telegram`,
`feat/r1-telegram-questions`, `feat/r1-telegram-screens`, `feat/r1-telegram-changes`, `feat/r1-telegram-money`,
`feat/r1-telegram-settings`). The work is done on Claude only (owner,
2026-12-22), so every step is `[inline: worker unavailable]`.
- Phase 2, from the phase 1 reviews: a public operation opens the transaction (`as_user`) and does its work in an inner
  function that takes the open connection, so operations can be combined (`Registry.get` and `value` already do this).
  `set_value`, `reset`, `set_timezone` and `set_display_name` need that split before a subscriber or seed calls them.
  A catalog test beside `check_row_security` requires `user_id` in every key between per-user tables, because foreign
  key checks bypass row security.
- Phase 5: `Registry.value` refuses a transaction not set to that user; choose there how `ticker` reads many users.
- Before the first long-running process (phase 5): `config.toml` holds all five DSNs. Give each process its own file, so
  `superuser_dsn` and `owner_dsn` never reach `bot`, `ticker`, `sender` or `jobs`.
- Phase 9, left open by the phase 1 re-review: `create_roles` checks what the five roles are members of, not who is a
  member of them (nor `ADMIN OPTION`); `setup-database` compares database names, not host and port; no `enable` command
  undoes `disable`.
- Phase 9, from phase 6: `skip_once` voiding the following date's messages is not handled. It has no real sequence
  today: a skip moves past today and the ticker queues only instants that have arrived.
- Phase 10, from the 8f review (latent while the bot is the only writer): `week_taps` reads the kept blocks before
  `set_blocks_in` takes the schedule lock, so two writers could lose a change; and an answer to «Cambiar fechas…» locks
  its `bot_prompt` row before the schedule lock, the reverse of `remove_trip_in` with its cascade (a possible deadlock).
- Owner to decide (8f review): «Día libre» and «Viajes» show the first `list_page_size` entries with no paging, so a
  later day or trip cannot be seen or removed until an earlier one passes.
- Phase 9, from the 8f re-review: the typed message «ahora trabajo de 9 a 0» still proposes 9:00 to 12:00
  (`read_about._hours` calls `afternoon_end`; only the typed answer of `/horario` keeps midnight).
