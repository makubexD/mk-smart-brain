# Plan: R1 phase 9b, backups and restore

Phase 9b of `docs/plan-r1.md`, the second part of phase 9. Spec: `docs/spec-operations.md` sections 3, 4, 5 and 7.
Branch: `feat/r1-operations-backups`.

`jobs` dumps the database, encrypts it with `age`, copies it off the machine with `rclone` and reports the `copia`
check. `bot` tells the owner when backups fail and after a recovery. A `restore` command rebuilds an empty PostgreSQL.

Acceptance: operations B1-B3, B5, B13-B16, and the `copia` row of B6.

Not in this phase: the «Copia de seguridad» screen, «Copiar ahora» and the Google sign-in (9c); Docker Compose, the
update command and every «Phase 9» note of the roadmap, `create_roles` membership checks included (9d).

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data and keys are invented (`age-keygen` in the test's own directory); no secret or personal data in any
  file (the repository is public).
- Logs, error messages and state files carry ids, codes, instants and exit statuses only: never titles, names, a DSN, a
  password, a key, a remote name or a tool's output.
- A tool (`pg_dump`, `pg_restore`, `age`, `rclone`) is run with an argument list, never a shell, with a timeout. No
  password or private key is in its arguments: the database goes in the `PG*` environment variables.
- No test reaches Google or Telegram: the remote is a local directory, the Bot API is `tests/fake_bot_api.py`.
- No `now()`, `current_date` or `current_timestamp` in SQL; Python passes the instant in.
- A step runs its own tests only, as `bash scripts/pg.sh uv run pytest -q <paths>`. The whole suite runs at the finish.
- No tunable number or bot text in code: numbers in the process's TOML file with a default, texts in `text/es.toml`.

## Decisions made in this plan

What the spec leaves open. **Owner: change any of them here before `/next`.**

| Choice | Value |
|---|---|
| «Account linked», until 9c signs in | the file `rclone.conf` exists in `BRAIN_STATE_DIR`; you make it once with `rclone config`. 9c writes the same file |
| With no account linked | no backup is made and `copia` fails; no chat message |
| Where the copy goes | `backup_folder` is an `rclone` destination, as `drive:cerebro` |
| Local encrypted copies | `copies/` in `BRAIN_STATE_DIR`, kept by the same retention rules |
| The plain dump | only in `work/` in `BRAIN_STATE_DIR` (0700), emptied before and after each run and when `jobs` starts |
| File name | `brain-20261225T080000Z.dump.age`, the instant in UTC |
| A half-uploaded file | uploaded as `<name>.part`, renamed only once size and MD5 match; leftovers go at the next good run |
| Weekly and monthly | on Monday and on day 1, at the chosen time |
| «Cada 6 horas» | at the chosen time and every 6 hours from it |
| After a failed run | tried again after `backup_retry_minutes`, default 30; it deletes the local copy it made, so an outage does not fill the disk |
| Two runs at once (`jobs` and the command) | one lock: the second one refuses |
| The two backup settings on `/ajustes` | not listed there; they get their own screen in 9c |
| «More than `backup_grace_hours` late» | counted from the first pass that found the run due, so leaving «Nunca» does not alert |
| «Nunca» and the `copia` check | it keeps getting good pings (not pinging it would alert) |
| Which days retention uses | UTC days |
| A backup made while the clock was far ahead | it may remove copies that then look old; accepted, as the newest always stays |
| A backup on demand, before 9c | `python -m brain backup` |
| The failing-backup message | once per run of failures, when you may be reminded (not asleep or working); dropped if a backup works first |
| With no backup ever made | «⚠️ Todavía no hay ninguna copia de seguridad.» |
| Restore must say what it is | `--recovery` (leaves the mark) or `--drill` (leaves none); one is required |
| The private key | a file given as `--identity`, for that run only |

## Step 1: the tools in CI `[inline: worker unavailable]`

Files: `.github/workflows/test.yml`, `README.md`.

- Before the tests, install `postgresql-client-17` (from the PostgreSQL apt repository, added with
  `/usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y`), `age` and `rclone`, and put
  `/usr/lib/postgresql/17/bin` on `GITHUB_PATH`. Print each tool's version.
- The README lists the three tools, with client tools of version 17 or later. Version 18 was checked on 2026-12-25 to
  dump from and restore into 17 (forced row security, `BYPASSRLS` role, `--create --exit-on-error`).

Test: none locally; the pull request's run shows the versions.

## Step 2: when a backup is due and which copies stay `[inline: worker unavailable]`

Files: `src/brain/backup_schedule.py` (new), `src/brain/settings_taps.py`, `tests/test_week_settings.py`,
`tests/test_backup_schedule.py` (new).

Pure functions and the two settings; no I/O.

- Declares into `settings.registry`: `backup_frequency` (str: `every_6h`, `daily`, `weekly`, `monthly`, `never`;
  default `daily`) and `backup_time` (time, 03:00), module `operations`.
- `/ajustes` lists and opens no setting of module `operations`, and `test_every_declared_setting_has_a_name` leaves that
  module out: without this, both break as soon as the settings are declared.
- `latest_slot(frequency, at: time, zone, now) -> datetime | None`: the last scheduled instant at or before `now`, in
  UTC; None for `never`.
- `is_outstanding(slot, ok_at, now) -> bool`: false with no slot; else true unless `slot <= ok_at <= now`, so a success
  stamped by a clock that was ahead does not count.
- `is_due(slot, ok_at, tried_at, now, retry) -> bool`: outstanding, and `tried_at` is None, before `slot`, after `now` or
  at least `retry` old.
- `to_remove(names, now, keep_all_days, keep_daily_days) -> set[str]`: of the names matching the file pattern, keep all
  younger than `keep_all_days`, the newest of each UTC day up to `keep_daily_days`, and always the newest one. Any
  other name is never returned. `name_for(now)` and `instant_of(name)` write and read the pattern.

Cases (B5, B16): each frequency just before, at and after its slot, in `America/Lima`; `every_6h` across midnight;
`never`; no `ok_at` is due at once; a run missed for three days is due once, and not again after `ok_at`; a failed try
is due again after 30 minutes, not after 29; a clock gone back, with `tried_at` and then `ok_at` ahead of `now` (both due); copies of 1, 6, 8, 30, 89, 91 and 400 days, two on one
day each side of 7 days; only one very old copy stays; foreign names and `.part` files are not returned.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_backup_schedule.py tests/test_week_settings.py tests/test_settings_screen.py`.

## Step 3: dump, check and encrypt `[inline: worker unavailable]`

Files: `src/brain/pg_tools.py` (new), `src/brain/backup_files.py` (new), `tests/test_backup_files.py` (new).

- `pg_tools.environment(dsn, database=None) -> dict[str, str]`: the process environment with `PGHOST`, `PGHOSTADDR`,
  `PGPORT`, `PGUSER`, `PGPASSWORD`, `PGDATABASE`, `PGSSLMODE`, `PGOPTIONS` and `PGCONNECT_TIMEOUT` from the DSN.
  `pg_tools.run(arguments, env, timeout)`: raises `ToolError(tool, status)` on a non-zero exit, a timeout or a missing
  program; returns standard output, which is never logged; the rest is discarded.
- `make(dsn, public_key, state_dir, name, timeout) -> Path`: empties and creates `work/` (0700); `pg_dump -Fc` into it;
  `pg_restore --list` on it; `age -r <key>` into `work/`, renamed into `copies/` only once `age` exits 0; `work/` is
  removed in a `finally`. A failed or killed run leaves no file in `copies/`.

Cases (B2, B15): the copy decrypts with the test key and `pg_restore --list` reads it; it holds no plain title from the
seeded data; no other file is left under `state_dir`; `copies/` and the file are closed to group and others; a dump
`pg_restore` cannot list, a bad public key, a wrong password and a timeout each raise and leave neither a plain file
nor a copy; a plain file left in `work/` by a killed run is gone after the next; an
`age` stopped halfway leaves nothing in `copies/`; no password is in any argument.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_backup_files.py`.

## Step 4: the remote and one whole run `[inline: worker unavailable]`

Files: `src/brain/backup.py` (new), `src/brain/backup_remote.py` (new), `tests/test_backup.py` (new).

- `backup_remote.Remote(folder, config_file, timeout)`: `upload(path, name)` copies to `<name>.part`; `describe(name)
  -> (size, md5) | None` by `rclone lsjson --hash --hash-type md5`; `rename(old, new)`; `names()`; `remove(name)`. Every
  call passes `--config`. Failures are `ToolError`.
- `backup.Config`: `dsn`, `folder`, `public_key` (all `repr=False`), `keep_all_days`, `keep_daily_days`, `timeout`.
- `backup.linked(state_dir) -> bool`: `rclone.conf` exists.
- `backup.run(config, state_dir, now, remote) -> int`: not linked raises `NotLinked` before anything; `make`; upload;
  compare size and MD5 with the local file, else raise `NotVerified`; rename; only then remove, from the remote and
  from `copies/`, what `to_remove` names for each, and the remote's `.part` files whose name matches the backup pattern. A failure while removing is logged
  and the run still counts. Returns the size. A run that fails removes its own local copy and nothing else.
- The whole run holds an exclusive `flock` on `backup.lock` in `BRAIN_STATE_DIR`; a second one raises `AlreadyRunning`
  and touches nothing. `backup.empty_work(state_dir)` empties `work/` under the same lock, and does nothing if it is held.
- Under that lock, `run` writes `backup.json` (a `run_state.Recorder` loaded inside the lock, so it is the file's only
  writer at any moment): `backup_tried_at`; on success `backup_ok_at`, `backup_ok_size` and no `backup_failed_at`; on
  failure `backup_failed_at`, kept if already there. `NotLinked` and `AlreadyRunning` write nothing.

Cases (B3, B5, B15), with a local directory as the remote: the copy arrives with its final name; a failing upload, a
short one and a wrong hash (a fake `Remote`) each raise, remove nothing and leave no final name; an old `.part` goes
after a good run and a foreign `.part` stays; old copies go on both sides only after a good run; a `pg_restore` failure uploads nothing; a failing
removal does not fail the run; not linked writes nothing; a failed run leaves earlier local copies and no new one;
a run started while another holds the lock refuses and leaves `work/` alone; `backup.json` after a success, two
failures and a success.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_backup.py`.

## Step 5: `jobs` runs the backups and the `copia` check `[inline: worker unavailable]`

Files: `src/brain/jobs.py`, `src/brain/backup_runs.py` (new), `src/brain/backup.py`, `src/brain/__main__.py`,
`jobs.example.toml`, `README.md`, `tests/test_backup_runs.py` (new), `tests/test_jobs.py`, `tests/test_config.py`.

- `README.md` says how to set up: the `age` key pair, the two new keys, `rclone config --config
  $BRAIN_STATE_DIR/rclone.conf` with the `drive.file` scope (the default path would leave the account unlinked), `ping_copia` and the third check.
- `tests/test_config.py`: its `JOBS` text and its expected `jobs.example.toml` gain the new keys.
- `backup.run` takes an optional `still_due()` asked inside the lock; `jobs` passes one that reads `backup.json` again,
  so a run the command has just finished is not repeated.

- `jobs.toml`: `backup_folder` and `backup_public_key` required; `ping_copia` optional, as the other pings;
  `keep_all_days` 7, `keep_daily_days` 90, `backup_grace_hours` 24, `backup_retry_minutes` 30,
  `backup_timeout_seconds` 1800.
- Each pass, as `backup`: the active owner's `backup_frequency`, `backup_time` and time zone, read inside `as_user`.
  With no owner or no database there is no run and no `copia` ping.
- The owner is read by a `SELECT` on `app_user` (active, `is_owner`), not `accounts.owner_id`, which `backup` may not
  execute; then `as_user` for the settings and the calendar's zone.
- `backup_runs.Runs` reads `backup.json` on every pass (step 4 writes it) and keeps only `backup_due_since` in
  `jobs.json`: set by the first pass that finds a run outstanding (`is_outstanding`, whatever the retry wait), cleared
  by any pass that finds none, `never` included; one later than `now` counts as `now`, and one at or before a
  `backup_ok_at` that is not after `now` restarts at `now` (a success since then, seen late). A due run starts on a one-worker thread, so pings go on; only one at a time. `AlreadyRunning` is not a failure. Any other
  error is logged by type, tool and status.
- `jobs` calls `backup.empty_work` when it starts.
- `copia` fails when no account is linked, or `backup_due_since` is older than the grace; with `never` it is good.
- `--once` waits for the run it started, then reads `backup.json` again, applies the rules above and pings.
- `python -m brain backup`: one run now with the same file, in the foreground; exits 1 when it fails, is not linked or
  another run holds the lock.

Cases (B6 `copia`, B16): a due run happens once and not again until the next slot; missed while off: once at start;
`never`: no run, good ping; not linked: `copia/fail`, no run; failing for 23 hours: good, for 25: fail, then a good run
recovers; a slow run does not stop the pings of the next pass, and no second one starts; leaving `never` with an old
copy does not fail; failing daily runs, then monthly with a good copy since the 1st: good; `backup_ok_at` and
`backup_due_since` ahead of the clock: a run, and late after the grace; two `--once` passes a slot and 25 hours apart, the first
run working: no false failure; failures, `jobs` stopped, a good run by the command, `jobs` back after the next slot: good; a restart keeps the instants; a disabled owner: no run and no `copia` ping; a run by the command
while `jobs` waits is not repeated by the next pass; a plain file in `work/` is gone when `jobs` starts; `jobs` without `backup_folder` or `backup_public_key` names the key;
no log line or `repr` holds the folder or the key.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_backup_runs.py tests/test_backup.py tests/test_jobs.py tests/test_config.py`.

## Step 6: `bot` tells about failures and recoveries `[inline: worker unavailable]`

Files: `src/brain/backup_notices.py` (new), `src/brain/bot.py`, `src/brain/layout.py`, `src/brain/text/es.toml`,
`tests/test_backup_notices.py` (new), `tests/test_texts.py`.

- After each good poll, beside the lost-updates notice, and only when the owner may be reminded
  (`Calendar.is_allowed(ItemRules(), now, urgent=False)`):
  - `backup.json` has `backup_failed_at` other than `bot.json`'s `told_backup_failure`: send «⚠️ No hay copia de
    seguridad desde {when}.», where `{when}` is «hoy a las 18:00», «ayer a las 18:00» or «el mar 22 dic a las 18:00» in
    the owner's zone; with no `backup_ok_at`, the text of the decisions table. Then record `told_backup_failure`.
  - `restored.json` holds `backup_at`: send «Recuperé tus datos con la copia del mar 22 dic, 18:00.» and «Lo que
    escribiste o marcaste después se perdió.», on two lines, then delete the file.
- Send failures are treated as in `lost_updates.send_notice` (kept or dropped by code, wait honoured, never stops the
  bot); move that shared part into one function there and use it from both.

Cases (B13): a failure while asleep: nothing, then once after waking; during work: once after work; a second poll: none;
a good run before it went: none; a new failure after a good run: once more; never a good run: the other text; today,
yesterday, older and last year; the restore notice once, the file gone; a 401 keeps both; a damaged `backup.json` or
`restored.json` sends nothing and the poll completes.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_backup_notices.py tests/test_lost_updates.py tests/test_texts.py`.

## Step 7: the restore command `[inline: worker unavailable]`

Files: `src/brain/restore.py` (new), `src/brain/db/checks.py` (new), `src/brain/__main__.py`, `src/brain/admin.py`,
`README.md`, `tests/test_restore.py` (new), `tests/test_isolation.py`.

- Move `EXEMPT`, `relations`, `columns`, `user_column` and `check_row_security` from `tests/test_isolation.py` into
  `db/checks.py`; the test imports them, and restore uses the same rule.

- `python -m brain restore <copy> --identity <key file> (--recovery | --drill)`, reading `config.toml` as
  `setup-database` does (same checks of the role DSNs, taken from `admin`).
- Before anything is written: the copy's name matches the pattern (its instant is the backup's); with `--recovery`,
  `run_state.directory()` is valid; the server, reached on the database `postgres`, has no database of the configured
  name.
- Order: `age -d -i <key file>` into a temporary 0700 directory; the database name in the dump's `pg_restore --list`
  header is the configured one; `create_roles` with no passwords, as superuser on `postgres`;
  `pg_restore --create --exit-on-error -d postgres` (it ignores `PGDATABASE`); remove the plain file (in a `finally`);
  `create_roles` with the passwords, on `postgres`; check.
- A failure after `pg_restore` started says to drop the database before trying again; nothing is dropped by the command.
- Check, against the restored database: no role of the app is superuser; only `ticker`, `resolver` and `backup` bypass
  row security; `resolver` cannot log in (accounts A5); `check_row_security` finds nothing. Print
  one line per table with its row count. A failed check exits 1 and leaves no mark.
- `--recovery` writes `restored.json` with `backup_at` in `BRAIN_STATE_DIR`, directly and not through `Recorder`, so
  that a failed write exits 1 and says so; `--drill` writes nothing and needs no state directory. No process is started and nothing is sent.
- A database that already exists stops the command before anything is written, roles included.
- The README gives the drill and the recovery commands.

Cases (B1, B14): a backup of two seeded users with locked items, restored into a second disposable server with no role of
the app (the test starts it as `scripts/pg.sh` does): equal row counts
per table, and accounts A1, A2 and A5 pass; a restored `app` login works with the configured password; nothing is sent and no process starts; `--recovery`
writes the mark with the copy's instant and `--drill` none; a wrong key, a damaged copy, a failed check, an existing
database, another database name and an unwritable mark each exit 1 with no mark and no plain file left; neither flag or both is an error; no password or key path in
any output.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_restore.py tests/test_admin.py tests/test_isolation.py`.

## Step 8: the specs and the roadmap `[inline: worker unavailable]`

Files: `docs/spec-operations.md`, `docs/plan-r1.md`.

Write into the spec what this phase decided (the decisions table; `backup_retry_minutes` and `backup_timeout_seconds`
in section 7), and mark 9b done in the roadmap. No code.

Test: none; read the diff.
