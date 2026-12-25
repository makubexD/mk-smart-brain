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
| A stuck message | one that `jobs` has seen overdue, pass after pass, for more than `stuck_minutes`: it measures how long delivery has been failing, not the message's age |
| After `jobs` starts | for `stale_minutes` a failing `vivo` is not sent; if it stays broken, healthchecks.io notices the missing pings |
| `ticker` fails for one user or item | that pass records no cycle, so `vivo` fails: reminders have stopped for someone |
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
  now; `problem(code)`; `solved()`; `get(key)`; `update(**values)`. The values live in memory, `get` reads them there, and a change stands even when
  writing it fails. Each change replaces the file at once (a temporary
  file in the same directory, then `os.replace`). Instants are written in ISO 8601 with their zone; `instant(text)`
  reads one, None for anything else. An `OSError` on writing is logged by its type only.

Cases: a cycle is read back; a restart keeps `last_cycle` and drops `problem`; a corrupt file reads as `{}` and is
overwritten by the next cycle; a directory made read-only logs, does not raise and `get` still returns the new value; `directory()` with the variable
unset, naming a file and naming a read-only directory each raises and names `BRAIN_STATE_DIR` but no path.

Test: `uv run pytest -q tests/test_run_state.py`.

## Step 2: `ticker` and `sender` record their cycles `[inline: worker unavailable]`

Files: `src/brain/ticker.py`, `src/brain/sender.py`, `src/brain/__main__.py`, `tests/test_run_state_processes.py`
(new), `tests/test_sender.py`, `tests/test_ticker_process.py`.

- `ticker.run` and `sender.run` take `record: run_state.Recorder | None = None`, so existing tests stand. A completed
  pass calls `record.cycle()`; a pass stopped by a database error does not. In `ticker`, neither does a pass in which a
  user's step or an item failed (`tick` reports failures apart from its count); `sender`'s per-user failures leave rows
  pending, which the stuck rule sees; a failed edit of a sent message is only logged, by choice.
- `sender`: a `channel.Misconfigured` answer sets the problem `cannot_send`; a `Sent`, `Rejected`, `Blocked` or `Wait`
  answer clears it, since each shows the token was accepted. A pass that calls nothing, or gets `Transient`, leaves it.
- `tests/test_sender.py` (its `config_directory` fixture, which `test_bot_config.py` also uses) and
  `tests/test_ticker_process.py` set `BRAIN_STATE_DIR` for the commands they run.
- `__main__`: `_run_ticker` and `_run_sender` make the recorder from `run_state.directory()` before connecting.

Cases: one `--once` pass of each writes `last_cycle` equal to the clock; a pass that raises a database error writes
none, and so does a `ticker` pass where one user's step raises; a `Misconfigured` send leaves `cannot_send`, an empty pass after it keeps it, a later `Sent` clears it; the
command without `BRAIN_STATE_DIR` exits 1 and names it.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_run_state_processes.py tests/test_delivery_send.py tests/test_sender.py
tests/test_ticker_process.py tests/test_bot_config.py`.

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
  `Unreachable` or a refusal 401, 403, 404 or 429 keeps it; another refusal drops it (logged by code). No owner or no
  linked chat keeps it. Any other error in the notice is logged by type and keeps it, so it cannot stop the bot; with
  the connection closed it is raised, and the loop reconnects.
- The text, in the owner's zone, days written by `layout.day_text`:
  «Estuve sin conexión del {since} al {until}.» and «Si escribiste algo en ese tiempo, puede que no lo tenga: envíalo
  otra vez.», on two lines.

Cases (B8): 30 hours without a poll, owner awake: the notice once, with both days; a second poll: none. 2 hours: none.
30 hours, owner asleep: nothing; the first poll after waking sends it once. A first start with no `bot.json`: nothing.
A restart between the gap and the send: still sent. Two gaps before waking: one notice from the first start to the
second end. A failed send, a 401 and a 403: kept, and sent
on the next poll. A render error: kept, and the poll completes.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_lost_updates.py tests/test_texts.py tests/test_bot_updates.py`.

## Step 6: what the outbox says about a failure `[inline: worker unavailable]`

Files: `src/brain/delivery.py`, `tests/test_delivery_failures.py`.

`error_code` must mean «the last try of this row failed».

- `_hold` (held for the calendar) sets `error_code` to null; `tries` stays, so the retry delay is as before.
- A `channel.Wait` answer to a send sets `error_code` `429` on the rows of the message sent, not on the others that
  `_hold_all` holds.

Cases: a failed row then held for work or sleep has no code and keeps its `tries`; a 429 leaves the code on the sent
rows only; a later `Sent` clears it.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_delivery_failures.py tests/test_delivery_due.py
tests/test_delivery_send.py`.

## Step 7: the two checks `[inline: worker unavailable]`

Files: `src/brain/health.py` (new), `tests/test_health.py` (new).

Read as `backup`, which reads every table. No ping and no file writing here.

- `alive(database_up: bool, states: Mapping[str, dict], now, stale: timedelta) -> bool`: false when the database is
  down, or `bot`, `ticker` or `sender` has no `last_cycle`, one older than `stale`, or one more than `stale` ahead of
  `now` (the clock went back).
- `overdue(conn, now, holidays) -> set[uuid.UUID]`: the pending `outbox` rows of active users who are awake and have a
  Telegram identity that is not blocked (a user with none can be sent nothing), whose `next_try_at` is null or past, or whose `error_code` is set. «Awake» is `Calendar.is_asleep` of
  `calendar_store.load_calendar_in` for that user, inside `as_user`.
- `telegram_ok(conn, states, now, stuck: timedelta, holidays, seen: dict) -> bool | None`: `seen` maps a row to the
  first pass that found it overdue; rows no longer overdue leave it. False when `bot`'s problem is `bad_token`,
  `sender`'s is `cannot_send`, an active user's Telegram identity has `blocked_at`, or a row has been in `seen` for more
  than `stuck`. With no connection it is judged from the state problems alone, None (no ping) when they are clean. A pass
  that cannot read `overdue` (no connection, one lost mid-pass, any other error) empties `seen`.

Cases (B6), each failing and then recovering: database down; each of the three processes with no cycle and with a stale
one; a cycle in the future; bad token; cannot send; blocked, then unblocked; a row due and not sent for 31 minutes of
passes; a row failing for 31 minutes with its retry instant ahead. Not failing: 29 minutes; a row held until the owner
wakes; a failing row while the owner sleeps; a row held by work after a failure (as step 6 leaves it); the first pass
after downtime with old `scheduled_for`; just unblocked; the first failure of a long-held row; `sent`, `void` and
`failed` rows; a disabled user's rows; a user with no Telegram identity; a row seen, then 40 minutes without a
database, on the first pass back. A repeated 429 for 31 minutes fails.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_health.py`.

## Step 8: the `jobs` process `[inline: worker unavailable]`

Files: `src/brain/jobs.py` (new), `src/brain/config.py`, `src/brain/__main__.py`, `jobs.example.toml` (new),
`.gitignore`, `README.md`, `tests/test_jobs.py` (new), `tests/test_config.py`.

- `config.load_optional(keys, name) -> dict[str, str]`: `""` for a key not written; a value that is not a text is a
  `ConfigError` naming the key.
- `jobs.toml`: `backup_dsn` (required); `ping_vivo`, `ping_telegram` (optional; an empty one is not pinged, and the
  check's name is logged at start); `health_every_minutes` 1 (not less than 1), `stale_minutes` 5, `stuck_minutes` 30,
  `ping_timeout_seconds` 10, `connect_timeout_seconds` 10, `statement_timeout_seconds` 30. An address is `https`, with no query and no trailing slash, else a `ConfigError` naming
  the key. The DSN and the addresses are `field(repr=False)`.
- `jobs.run(settings, clock, holidays, client, once)`: it keeps `seen` between passes. Each pass connects as `backup`
  with those two timeouts, reads the three state files, runs both checks and pings: the address
  for good, the address with `/fail` for failing; a failing `vivo` in the first `stale_minutes` after start sends
  nothing, except with `--once`, which pings what it finds. Any `psycopg.Error` in a pass, connecting included, is «database down» for that pass and is logged by type.
  Any other error but `ConfigError` is logged by type and the next pass runs.
- A ping succeeded only on a 2xx whose body is `OK` (healthchecks.io answers 200 `OK (not found)` to a wrong address).
  Otherwise, and on `httpx.HTTPError` or `httpx.InvalidURL`, log the check's name and the status or error type, never
  the body or the address; the pass goes on. The `httpx` and `httpcore` loggers are silenced, as in `bot_api`.
- `python -m brain jobs [--once]`; the README lists it, its file and `BRAIN_STATE_DIR` for all four processes, and
  says to set each check's Period to `health_every_minutes` and its Grace Time to 5 minutes, then to stop `jobs` once
  and see that the mail arrives.

Cases (B7): each ping is a `GET` with an empty body, to exactly the configured address or that plus `/fail`; an empty
address sends nothing; no log line holds an address. A body other than `OK` and an invalid address are logged and the pass goes on. A
wrong `backup_dsn` user stops with `ConfigError`; an unreachable database, or one lost mid-pass, pings `vivo/fail` once
`stale_minutes` have passed since start, and nothing before. The settings' `repr` holds no DSN or address. A missing `backup_dsn` names it (B12).

Test: `bash scripts/pg.sh uv run pytest -q tests/test_jobs.py tests/test_config.py`.

## Step 9: the specs and the roadmap `[inline: worker unavailable]`

Files: `docs/spec-operations.md`, `docs/spec-delivery.md` (what `error_code` means), `docs/plan-r1.md`.

Write into the spec what this phase decided (the state directory, the stuck rule, the notice's dates and time,
`/fail`), and mark 9a done in the roadmap. No code.

Test: none; read the diff.
