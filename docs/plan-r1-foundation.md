# Plan: R1 phase 1, foundation and accounts

Phase 1 of `docs/plan-r1.md`. Spec: `docs/spec-accounts.md`. Branch: `feat/r1-foundation`, from `main`.

Covers accounts A1-A7, A11-A13, A15-A17 and operations B4, B12. A8 and A9 are R2; A10 and A14 are phase 8. So the
link code table and its functions are not built here.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data is invented; no secrets or personal data in any file (the repository is public).
- `spikes/` is reference only: copy the pattern, do not import from it.
- Logs carry `user_id` and ids, never names, `external_id` or message text.
- No `now()`, `current_date` or `current_timestamp` in SQL; Python passes the instant in.
- `uv.lock` is committed with the step that changes dependencies.
- From step 5 on, a step is accepted only when the whole suite also passes:
  `bash scripts/pg.sh uv run pytest -q`.

## Step 1: Project skeleton `[inline: worker unavailable]`

Files: `pyproject.toml`, `.gitignore`, `src/brain/__init__.py`, `tests/test_package.py`.

Create branch `feat/r1-foundation` from `main` first. If `main` has no `docs/plan-r1.md`, stop: the owner merges the
documents branch first. `pyproject.toml`: `[build-system]` with `uv_build`, package `brain` in `src/` layout,
`requires-python >=3.14`, dependencies `psycopg[binary]` and `tzdata`, dev group `pytest`; pytest `testpaths = ["tests"]`. `.gitignore`: `.venv/`,
`__pycache__/`, `.pytest_cache/`, `config.toml`, `*.dump`, `*.age`, `.claude/settings.local.json`.

Cases: `import brain` works.

Test: `uv run pytest -q tests/test_package.py`

## Step 2: Disposable test database `[inline: worker unavailable]`

Files: `scripts/pg.sh`, `tests/conftest.py`, `tests/test_database.py`.

`scripts/pg.sh` is `spikes/pg.sh`, exporting `TEST_DSN`. `conftest.py` has three fixtures, each returning a superuser
DSN: `database` (session scope, `brain_test`, shared), and two of function scope with a unique name, dropped afterwards:
`bare_database`, which nothing is ever run on, and `empty_database`, built on it (later steps add its roles). They read
`TEST_DSN` only when requested, so tests without a database run alone; requested without it, they fail with the `pg.sh`
command to use.

Cases: the fixture's database answers `SELECT current_database()` with `brain_test`; its server version is 17; two `empty_database` uses get different, empty databases.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_database.py`

## Step 3: Database roles `[inline: worker unavailable]`

Files: `src/brain/db/__init__.py`, `src/brain/db/roles.py`, `tests/conftest.py`, `tests/test_roles.py`.

Two functions, both run by a superuser and safe to run twice. `create_roles(conn, passwords=None)` is cluster-wide and
builds `spec-accounts.md` section 3 point 4 (with no passwords it leaves them unchanged, for restore).
`prepare_database(conn)` sets up the connected database.

| Role | Attributes |
|---|---|
| `owner`, `app` | `LOGIN` |
| `ticker`, `backup` | `LOGIN BYPASSRLS` |
| `resolver` | `NOLOGIN BYPASSRLS` |

`create_roles` also runs `GRANT resolver TO owner WITH INHERIT FALSE, SET TRUE`. `prepare_database` makes `owner` own
schema `public`; revokes `CREATE` on
`public` and `TEMPORARY` on the database from `PUBLIC`; grants `USAGE` on `public` to the other four; sets default
privileges so tables and sequences `owner` creates are `SELECT` for `backup`. Passwords are passed in, never written in
the file. `database` and `empty_database` call both functions with test passwords (`bare_database` never gets either), and `conftest.py` gains
`connect(database, role)`.

Cases (A5): no role is a superuser; only `ticker`, `resolver`, `backup` bypass RLS; `resolver` cannot log in; running
it twice succeeds; `app` cannot create a table or a temporary table.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_roles.py`

## Step 4: Migration runner `[inline: worker unavailable]`

Files: `src/brain/db/migrate.py`, `src/brain/migrations/__init__.py`, `tests/test_migrate.py`, `tests/conftest.py`.

`migrate(owner_conn, directory, at)` applies `NNNN_name.sql` files in number order, each in its own transaction, and
records `version`, `name`, `sha256`, `applied_at` (= `at`) in `schema_migration`. It refuses a duplicate or missing
number and a changed applied file. The default directory is `src/brain/migrations/`, inside the package. The `database`
fixture runs it after the roles; `empty_database` does not. A new function fixture `fresh_database` is an empty one
with the migrations applied. `test_migrate.py` uses `empty_database`.

Cases, on temporary directories: two files apply in order; a second run applies nothing; a failing file leaves no
trace and is not recorded; a gap, a duplicate number and an edited applied file are each refused.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_migrate.py`

## Step 5: Accounts tables and grants `[inline: worker unavailable]`

Files: `src/brain/migrations/0001_accounts.sql`, `tests/test_accounts_schema.py`.

`app_user`, `user_identity`, `user_setting` (`value jsonb`) with the fields and rules of `spec-accounts.md` section 2
(`is_owner` has a partial unique index):
`user_identity` primary key `(user_id, channel)`, unique `(channel, external_id)`; `user_setting` primary key
`(user_id, key)`. Forced row security with the policy of section 3 point 2 (`app_user` on `id`).

| Role | Grants |
|---|---|
| `app` | `SELECT` on the three; `UPDATE (display_name, timezone)` on `app_user`; `UPDATE (blocked_at)` on `user_identity`; insert, update, delete on `user_setting` |
| `ticker` | `SELECT` on `app_user (id, timezone, status)`, `user_identity`, `user_setting` |

Cases: A7 (the same `channel` and `external_id` for a second user fails); A15 (`ticker` reads every user's identities,
time zones and settings, and cannot insert, update or delete them, nor read `display_name`); A16 (`app` setting
`status` fails); A17 (`app` insert or delete on `user_identity` fails); a second identity on one channel for one user
fails; a second `is_owner` user fails and `app` cannot set it.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_accounts_schema.py`

## Step 6: Isolation tests for every table `[inline: worker unavailable]`

Files: `tests/seed.py`, `tests/test_isolation.py`, `tests/conftest.py`.

`seed.py` holds one function per table that writes a row for a given user (as superuser), in dependency order. The
tests read the catalog, so a later table is checked without editing them. `schema_migration` is the only exemption.

Cases:

1. A1: for every table and view in `public`, with users A and B seeded, `app` as A sees rows and none of B's. A table
   with no seed function fails the test.
2. A2: with no `app.user_id`, `app` and `owner` get zero rows from every table and view.
3. A4, on every table, with the columns and privileges read from the catalog (`has_column_privilege`), as `app` set to
   B: where the privilege is held, `UPDATE` and `DELETE` of A's rows affect 0 rows, and `INSERT` as A (giving only the
   user column) or moving B's row to A fails with the row-security error; where it is not held, permission is denied.
   Control: an update `app` is granted, on B's own row, affects 1 row.
4. A6: every table has `user_id` (`app_user`: `id`) and row security enabled and forced; every view has
   `security_invoker`.
5. Operations B4: `backup` has `SELECT` on every table and sequence, and no write grant.
6. The checks of 4, 5 and 7 are functions that take an open connection. Run in a rolled-back superuser transaction
   that creates a table and a function without them, each reports it (a superuser's table gets no default grant).
7. Every `SECURITY DEFINER` function has a fixed `search_path` and no `EXECUTE` for `PUBLIC`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_isolation.py`

## Step 7: The one function that sets the user `[inline: worker unavailable]`

Files: `src/brain/db/session.py`, `tests/test_session.py`.

`connect(dsn)` (`autocommit=True`, `read committed`; transactions exist only in explicit blocks) and a context manager `as_user(conn, user_id)`:
one transaction, `set_config('app.user_id', ..., true)`. It refuses a connection already in a transaction, because the
setting would outlive the block. No other code in `src/` may contain `app.user_id` outside SQL migrations.

Cases: A3 (after the block, the same connection sees zero rows); the same after an exception inside it; nested use
raises; a scan of `src/brain/**/*.py` finds `app.user_id` only in `session.py`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_session.py`

## Step 8: Pre-login functions `[inline: worker unavailable]`

Files: `src/brain/migrations/0002_resolver.sql`, `src/brain/accounts.py`, `tests/test_resolver.py`.

`resolve_identity(channel, external_id)` returns the `user_id` of an active user or nothing.
`unlink_identity(channel)` removes the current user's identity unless it is the last one, serialised per user with
`pg_advisory_xact_lock`. Both `SECURITY DEFINER`, `SET search_path = pg_catalog, public, pg_temp`, `EXECUTE` revoked
from `PUBLIC` and granted to `app`, then owned by `resolver` (grant `resolver` `CREATE` on `public` for the ownership
change and revoke it in the same migration). `resolver` gets only `SELECT` on `app_user` and `user_identity` and
`DELETE` on `user_identity`. `accounts.py` wraps both and adds `set_timezone(conn, user_id, name)`, which accepts only
a `zoneinfo` name, and `set_display_name(conn, user_id, name)`, not empty.

Cases: a linked active user resolves; an unknown id and a wrong channel give nothing; A11 (a disabled user is not
resolved); A13 (unlinking the only channel is refused); with two channels one is removed and only for the current user;
two concurrent unlinks leave one; `ticker` and `backup` cannot execute either; a valid zone and name are stored, an
unknown zone and an empty name are refused, and another user is unchanged.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_resolver.py tests/test_isolation.py`

## Step 9: Configuration and secrets `[inline: worker unavailable]`

Files: `src/brain/config.py`, `config.example.toml`, `tests/test_config.py`.

`load(required)` reads `config.toml` from the directory in `BRAIN_CONFIG_DIR`. It stops, naming the key and never a
value, on a missing or empty required key, an unreadable or unparsable file, or a directory or file readable by group or
others, or when the directory or a parent contains `.git`. `config.example.toml` lists `superuser_dsn`, `owner_dsn`,
`app_dsn`, `ticker_dsn`, `backup_dsn`, all empty.

Cases (operations B12): a complete file loads; each failure above stops and names its cause; no message or log record
contains any configured value; the example file holds only empty values.

Test: `uv run pytest -q tests/test_config.py`

## Step 10: Clock `[inline: worker unavailable]`

Files: `src/brain/clock.py`, `tests/test_clock.py`.

`Clock.now()` returns an aware UTC `datetime`. `SystemClock`, and `FixedClock` with `set` and `advance`.

Cases: both return aware UTC; `FixedClock` moves only when told and refuses a naive time; a guard test scans
`src/brain/`: in Python, except `clock.py`, for `datetime.now(`, `date.today(`, `utcnow` and `time.time(`; in SQL,
including strings inside Python, for `now(`, `current_date`, `current_time`, `current_timestamp`, `localtime`,
`localtimestamp` and `clock_timestamp`. `clock.now()` on a passed clock is allowed.

Test: `uv run pytest -q tests/test_clock.py`

## Step 11: Settings registry `[inline: worker unavailable]`

Files: `src/brain/settings.py`, `tests/test_settings.py`.

A `Registry` object holds `Setting(key, kind, default, module, validate=None)`, with `kind` one of
`bool`, `int`, `str`, `time` (stored as `"HH:MM"`); `bool` is not accepted as `int`. Modules declare into one default
registry; tests make their own. `get(conn, user_id, key)` returns the user's row or the default;
`set_value(conn, user_id, key, value, at)` validates and stores; `reset(conn, user_id, key, at)` deletes the row. All run inside
`as_user` and also filter by `user_id`, because `ticker` bypasses row security. A later module
subscribes with `registry.on_change(key, callback)`; `set_value` and `reset` call each `callback(conn, user_id, at)` in
the same transaction. A stored value that no longer validates gives the default and logs the key. The list of declared
settings is readable, for `/ajustes`.

Cases, with test settings: no row gives the default; set then get for each kind; a wrong type is refused; an unknown key
raises; reset returns the default; a second declaration of one key raises; a failing `validate` is refused; a callback registered after the declaration receives `at` on set and
reset, and its failure undoes the change; user B, as `app` and as `ticker`, does not get user A's value; a stale stored value gives
the default; the registry lists its declared settings.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_settings.py`

## Step 12: Spanish text file `[inline: worker unavailable]`

Files: `src/brain/texts.py`, `src/brain/text/es.toml`, `tests/test_texts.py`.

A `Texts` object holds keys and placeholders (`declare("key", "name", ...)`). Modules declare into one default object,
and `texts.py` lists the modules to import before it is checked; tests make their own. `render(key, **values)` reads
`es.toml` and refuses an undeclared key or a missing or extra value. `check(declared, file)` lists missing keys, unused
keys and placeholders that differ. The file ships inside the package and is empty until a module adds text.

Cases: `check` reports each of the three problems on fixtures; the real declarations and `es.toml` agree; `render`
fills placeholders and refuses each bad call.

Test: `uv run pytest -q tests/test_texts.py`

## Step 13: Database commands `[inline: worker unavailable]`

Files: `src/brain/admin.py`, `src/brain/__main__.py`, `tests/test_setup.py`.

`python -m brain setup-database` connects with `superuser_dsn`, takes each role's password from its DSN in the
configuration, and runs `create_roles` and `prepare_database`. `python -m brain migrate` runs the migrations with
`owner_dsn`. The database itself must already exist.

Cases, on `bare_database`, with a temporary configuration directory whose role passwords differ from the test ones:
after both commands each role connects with its new password, `owner` owns schema `public` and `app` cannot create a
temporary table; running both again succeeds; output and logs contain no DSN or password. Roles are shared by the whole
server, so the test's teardown runs `create_roles` with the normal test passwords, also after a failure.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_setup.py`

## Step 14: User commands `[inline: worker unavailable]`

Files: `src/brain/admin.py`, `src/brain/__main__.py`, `tests/test_admin.py`.

`python -m brain create-owner --telegram-id <id> --name <name>`, `relink --user <id> --telegram-id <id>` and
`disable --user <id>`, connecting as `owner` with `owner_dsn`. Each runs inside `as_user`.

- `create-owner` generates the user id in Python and, inside `as_user(conn, new_id)`, in this order: lift forced row
  security on `app_user` (`NO FORCE`, whose lock serialises two calls); refuse if any user exists; insert the user with
  `is_owner`; restore `FORCE`; write the identity; run a list of new-user seed functions (empty now; phases 2 and 4 add to it).
- `relink` and `disable` fail, saying so, if the id matches no user. `relink` replaces the Telegram identity and clears
  `blocked_at`.

Cases, on `fresh_database`: A12 (a second `create-owner` is refused and changes nothing); two concurrent calls make one
user; row security is forced afterwards, also after a failure; a failing seed function leaves no user; `relink` to an id
already linked elsewhere fails; a disabled user is not resolved; output and logs carry no `external_id` or name.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_admin.py tests/test_isolation.py`

## Step 15: Tests on every pull request `[inline: worker unavailable]`

Files: `.github/workflows/test.yml`, `README.md`.

On `pull_request` and on push to `main`: check out, install `uv`, run `bash scripts/pg.sh uv run --locked pytest -q`.
Actions pinned to a commit, `permissions: contents: read`, no secrets. `README.md`: what the project is, the test
command and where the specs are.

This pull request changes a workflow, so `pr-ready` will not pass it: the owner merges it.

Test: `bash scripts/pg.sh uv run --locked pytest -q`
