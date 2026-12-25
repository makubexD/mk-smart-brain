# Plan: R1 phase 9a, knowing it stopped

Phase 9a of `docs/plan-r1.md`, the first part of phase 9. Spec: `docs/spec-operations.md` section 5 (and section 7 for
its settings). Branch: `feat/r1-operations`.

Each process records its last good cycle and its problem in a shared directory. A new `jobs` process reads them and the
database and pings healthchecks.io. `bot` tells the owner when updates may have been lost.

Acceptance: operations B7, B8, and the `vivo` and `telegram` rows of B6.

Not in this phase: backups, restore and the `copia` check (9b), the «Copia de seguridad» screen (9c), Docker Compose,
the update command and the audit leftovers (9d).

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data is invented; no secrets or personal data in any file (the repository is public).
- Logs, error messages and state files carry ids, codes and instants only: never titles, names, message text, provider
  text, a DSN, a token or a ping address.
- No `now()`, `current_date` or `current_timestamp` in SQL; Python passes the instant in.
- No test calls the real Telegram or healthchecks.io: `tests/fake_bot_api.py` and an `httpx.MockTransport`.
- A step runs its own tests only, as `bash scripts/pg.sh uv run pytest -q <paths>`. The whole suite runs at the finish.
- No tunable number or bot text in code: numbers in the process's TOML file with a default, texts in `text/es.toml`.

## Decisions made in this plan

What the spec leaves open. **Owner: change any of them here before `/next`.**

| Choice | Value |
|---|---|
| Where the state files are | the environment variable `BRAIN_STATE_DIR`; `ticker`, `sender`, `bot` and `jobs` stop at start without it |
| A state file that cannot be written | logged, and the process goes on: the `vivo` check then fails on its own |
| How a check fails | a request to the check's address with `/fail` after it; a good one is the address itself. Both are `GET` |
| A stuck message | pending and due for more than `stuck_minutes`: from `scheduled_for` once a send has failed, else from its retry instant; none counts while its user is asleep |
| While the database is down | `vivo` fails; `telegram` is not pinged, so healthchecks.io may mail for both once it has waited too long |
| When the lost-updates notice goes | as soon as the owner is not asleep, work hours included |
| Its dates | as the rest of the bot writes them: «del sáb 19 dic al lun 21 dic» |
| A second gap before the first notice went | one notice, from the start of the first gap to the end of the second |
| `lost_after_hours` | in `bot.toml`, default 24 |
| Missing holiday years, to the owner | later (9d): the spec has no message for it |

## Step 1: the state files `[inline: worker unavailable]`

Files: `src/brain/run_state.py` (new), `tests/test_run_state.py` (new).

- `directory() -> Path`: from `BRAIN_STATE_DIR`; `config.ConfigError` naming the variable when it is unset, not a
  directory or not writable.
- `read(directory, process) -> dict`: the content of `<process>.json`; `{}` when it is missing, unreadable, not JSON or
  not an object.
- `Recorder(directory, process, clock)`: loads the file when made and drops `problem`. `cycle()` sets `last_cycle` to
  now; `problem(code)`; `solved()`; `get(key)`; `update(**values)`. Each change replaces the file at once (a temporary
  file in the same directory, then `os.replace`). Instants are written in ISO 8601 with their zone; `instant(text)`
  reads one, None for anything else. An `OSError` on writing is logged by its type only.

Cases: a cycle is read back; a restart keeps `last_cycle` and drops `problem`; a corrupt file reads as `{}` and is
overwritten by the next cycle; a directory made read-only logs and does not raise; `directory()` with the variable
unset, naming a file and naming a read-only directory each raises and names `BRAIN_STATE_DIR` but no path.

Test: `uv run pytest -q tests/test_run_state.py`.

## Step 2: `ticker` and `sender` record their cycles `[inline: worker unavailable]`

Files: `src/brain/ticker.py`, `src/brain/sender.py`, `src/brain/__main__.py`, `tests/test_run_state_processes.py`
(new).

- `ticker.run` and `sender.run` take `record: run_state.Recorder | None = None`, so existing tests stand. A completed
  pass calls `record.cycle()`; a pass stopped by a database error does not.
- `sender`: a `channel.Misconfigured` answer sets the problem `cannot_send`; a `channel.Sent` answer clears it. A pass
  that sends nothing leaves it.
- `__main__`: `_run_ticker` and `_run_sender` make the recorder from `run_state.directory()` before connecting.

Cases: one `--once` pass of each writes `last_cycle` equal to the clock; a pass that raises a database error writes
none; a `Misconfigured` send leaves `cannot_send`, an empty pass after it keeps it, a later `Sent` clears it; the
command without `BRAIN_STATE_DIR` exits 1 and names it.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_run_state_processes.py tests/test_delivery_send.py`.

## Step 3: `bot` records its polls `[inline: worker unavailable]`

Files: `src/brain/bot.py`, `src/brain/__main__.py`, `tests/test_bot_state.py` (new), `tests/test_bot_config.py`,
`tests/test_bot_updates.py`.

- `Bot` takes `record: run_state.Recorder | None = None`. After a `getUpdates` that answered, `poll_once` calls
  `record.solved()` and `record.cycle()`.
- A `Refused` with a code in `BAD_TOKEN_CODES`, wherever `_poll_until_stopped` catches it and from `_set_menu`, sets
  the problem `bad_token`.
- `_run_bot` makes the recorder; `test_bot_config.py` sets `BRAIN_STATE_DIR` for its `bot --once`.

Cases: a poll writes `last_cycle`; an `Unreachable` poll leaves the earlier one; a 401 leaves `bad_token` and no new
cycle; the next good poll clears it.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_bot_state.py tests/test_bot_config.py tests/test_bot_updates.py`.

## Step 4: who the owner is `[inline: worker unavailable]`

Files: `src/brain/migrations/0019_owner_id.sql` (new), `src/brain/accounts.py`, `tests/test_resolver.py`.

- The function `owner_id() returns uuid`: the active user with `is_owner`, else null. Written as `resolve_identity` in
  `0002_resolver.sql` is: `SECURITY DEFINER`, the same `search_path`, owned by `resolver`, `EXECUTE` revoked from
  `PUBLIC` and granted to `app` only.
- `accounts.owner_id(conn) -> uuid.UUID | None` calls it.

Cases: as `app` with no user set it returns the owner; a disabled owner gives null; no user gives null; `ticker` and
`backup` are refused `EXECUTE`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_resolver.py tests/test_isolation.py tests/test_migrate.py`.

## Step 5: updates lost while off `[inline: worker unavailable]`

Files: `src/brain/lost_updates.py` (new), `src/brain/bot.py`, `src/brain/layout.py` (declares the `bot.*` keys),
`src/brain/text/es.toml`, `bot.example.toml`, `tests/test_lost_updates.py` (new),
`tests/test_texts.py`.

- `bot.Config.lost_after_hours`, default 24.
- Before a good poll writes its cycle, compare it with the previous `last_cycle`: a gap over `lost_after_hours` records
  `lost_since` (kept if already there) and `lost_until` (now) in `bot.json`.
- After the poll's updates, if a notice is recorded: find the owner (`accounts.owner_id`), load the calendar, and if
  the owner is not asleep send the notice by `sendMessage` to the owner's Telegram id, then remove the record. An
  `Unreachable` or a 429 keeps it; another refusal drops it (logged by code). No owner or no linked chat keeps it.
- The text, in the owner's zone, days written by `layout.day_text`:
  «Estuve sin conexión del {since} al {until}.» and «Si escribiste algo en ese tiempo, puede que no lo tenga: envíalo
  otra vez.», on two lines.

Cases (B8): 30 hours without a poll, owner awake: the notice once, with both days; a second poll: none. 2 hours: none.
30 hours, owner asleep: nothing; the first poll after waking sends it once. A first start with no `bot.json`: nothing.
A restart between the gap and the send: still sent. Two gaps before waking: one notice from the first start to the
second end. A failed send: sent on the next poll.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_lost_updates.py tests/test_texts.py tests/test_bot_updates.py`.

## Step 6: the two checks `[inline: worker unavailable]`

Files: `src/brain/health.py` (new), `tests/test_health.py` (new).

Read as `backup`, which reads every table. No ping and no file writing here.

- `alive(database_up: bool, states: Mapping[str, dict], now, stale: timedelta) -> bool`: false when the database is
  down, or `bot`, `ticker` or `sender` has no `last_cycle` or one older than `stale`.
- `telegram_ok(conn, states, now, stuck: timedelta, holidays) -> bool`: false when `bot`'s problem is `bad_token`,
  `sender`'s is `cannot_send`, an active user's Telegram identity has `blocked_at`, or a pending `outbox` row of an
  active user is stuck (the rule in the decisions table). «Asleep» is `Calendar.is_asleep` of
  `calendar_store.load_calendar_in` for that user, inside `as_user`.
- With no connection, `telegram_ok` is judged from the state problems alone and is None (no ping) when they are clean.

Cases (B6), each failing and then recovering: database down; each of the three processes with no cycle and with a stale
one; bad token; cannot send; blocked, then unblocked; a row due 31 minutes ago with no try; a row with tries whose
retry instant is ahead but scheduled 31 minutes ago. Not failing: 29 minutes; a row held until the owner wakes; a row
overdue while the owner sleeps; `sent`, `void` and `failed` rows; a disabled user's rows.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_health.py`.

## Step 7: the `jobs` process `[inline: worker unavailable]`

Files: `src/brain/jobs.py` (new), `src/brain/config.py`, `src/brain/__main__.py`, `jobs.example.toml` (new),
`.gitignore`, `README.md`, `tests/test_jobs.py` (new), `tests/test_config.py`.

- `config.load_optional(keys, name) -> dict[str, str]`: `""` for a key not written; a value that is not a text is a
  `ConfigError` naming the key.
- `jobs.toml`: `backup_dsn` (required); `ping_vivo`, `ping_telegram` (optional; an empty one is not pinged);
  `health_every_minutes` 1, `stale_minutes` 5, `stuck_minutes` 30.
- `jobs.run(settings, clock, holidays, client, once)`: each pass connects as `backup` (a failure to connect is
  «database down»), reads the three state files, runs both checks and pings: the address for good, the address with
  `/fail` for failing. A ping that fails is logged by check name and error type, and the pass goes on. The `httpx` and
  `httpcore` loggers are silenced, as in `bot_api`.
- `python -m brain jobs [--once]`; the README lists it, its file and `BRAIN_STATE_DIR` for all four processes.

Cases (B7): each ping is a `GET` with an empty body, to exactly the configured address or that plus `/fail`; an empty
address sends nothing; no log line holds an address. A wrong `backup_dsn` user stops with `ConfigError`; an unreachable
database pings `vivo/fail`. A missing `backup_dsn` names it (B12).

Test: `bash scripts/pg.sh uv run pytest -q tests/test_jobs.py tests/test_config.py`.

## Step 8: the specs and the roadmap `[inline: worker unavailable]`

Files: `docs/spec-operations.md`, `docs/plan-r1.md`.

Write into the spec what this phase decided (the state directory, the stuck rule, the notice's dates and time,
`/fail`), and mark 9a done in the roadmap. No code.

Test: none; read the diff.
