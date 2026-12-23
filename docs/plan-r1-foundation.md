# Plan: R1 phase 1, foundation and accounts

Phase 1 of `docs/plan-r1.md`. Spec: `docs/spec-accounts.md`. Branch: `feat/r1-foundation`.

Covers accounts A1-A7, A11-A13, A15-A17 and operations B4, B12. A8 and A9 are R2; A10 and A14 are phase 8. So the
link code table and its functions are not built here.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data is invented; no secrets or personal data in any file (the repository is public).
- `spikes/` is reference only: copy the pattern, do not import from it.
- Logs carry `user_id` and ids, never names, `external_id` or message text.
- No `now()`, `current_date` or `current_timestamp` in SQL; Python passes the instant in.
- `uv.lock` is committed with the step that changes dependencies.

## Step 1: Project skeleton `[inline: worker unavailable]`

Files: `pyproject.toml`, `.gitignore`, `src/brain/__init__.py`, `tests/test_package.py`.

Create branch `feat/r1-foundation` first. `pyproject.toml`: package `brain` in `src/` layout, `requires-python >=3.14`,
dependency `psycopg[binary]`, dev group `pytest`; pytest `testpaths = ["tests"]`. `.gitignore`: `.venv/`,
`__pycache__/`, `.pytest_cache/`, `config.toml`, `*.dump`, `*.age`, `.claude/settings.local.json`.

Cases: `import brain` works.

Test: `uv run pytest -q tests/test_package.py`

## Step 2: Disposable test database `[inline: worker unavailable]`

Files: `scripts/pg.sh`, `tests/conftest.py`, `tests/test_database.py`.

`scripts/pg.sh` is `spikes/pg.sh`, exporting `TEST_DSN`. `conftest.py`: a session fixture `database` that drops and
creates `brain_test` through `TEST_DSN` and returns its superuser DSN. It reads `TEST_DSN` only when requested, so
tests without a database run alone; requested without it, it fails with the `pg.sh` command to use.

Cases: the fixture's database answers `SELECT current_database()` with `brain_test`; its server version is 17.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_database.py`

## Step 3: Database roles `[inline: worker unavailable]`

Files: `src/brain/db/__init__.py`, `src/brain/db/roles.py`, `tests/conftest.py`, `tests/test_roles.py`.

`bootstrap_roles(superuser_conn, passwords)`, safe to run twice, builds `spec-accounts.md` section 3 point 4:

| Role | Attributes |
|---|---|
| `owner`, `app` | `LOGIN` |
| `ticker`, `backup` | `LOGIN BYPASSRLS` |
| `resolver` | `NOLOGIN BYPASSRLS` |

It also: makes `owner` own schema `public`; `GRANT resolver TO owner WITH INHERIT FALSE, SET TRUE`; revokes `CREATE` on
`public` and `TEMPORARY` on the database from `PUBLIC`; grants `USAGE` on `public` to the other four; sets default
privileges so tables and sequences `owner` creates are `SELECT` for `backup`. Passwords are passed in, never written in
the file. The `database` fixture calls it with test passwords, and `conftest.py` gains `connect(role)`.

Cases (A5): no role is a superuser; only `ticker`, `resolver`, `backup` bypass RLS; `resolver` cannot log in; running
it twice succeeds; `app` cannot create a table or a temporary table.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_roles.py`

## Step 4: Migration runner `[inline: worker unavailable]`

Files: `src/brain/db/migrate.py`, `tests/test_migrate.py`, `tests/conftest.py`.

`migrate(owner_conn, directory, at)` applies `NNNN_name.sql` files in number order, each in its own transaction, and
records `version`, `name`, `sha256`, `applied_at` (= `at`) in `schema_migration`. It refuses a duplicate or missing
number and a changed applied file. The default directory is `src/brain/migrations/`, inside the package. The `database`
fixture runs it after the roles.

Cases, on temporary directories: two files apply in order; a second run applies nothing; a failing file leaves no
trace and is not recorded; a gap, a duplicate number and an edited applied file are each refused.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_migrate.py`

## Step 5: Accounts tables and grants `[inline: worker unavailable]`

Files: `src/brain/migrations/0001_accounts.sql`, `tests/test_accounts_schema.py`.

`app_user`, `user_identity`, `user_setting` (`value jsonb`) with the fields and rules of `spec-accounts.md` section 2:
`user_identity` primary key `(user_id, channel)`, unique `(channel, external_id)`; `user_setting` primary key
`(user_id, key)`. Forced row security with the policy of section 3 point 2 (`app_user` on `id`).

| Role | Grants |
|---|---|
| `app` | `SELECT` on the three; `UPDATE (display_name, timezone)` on `app_user`; `UPDATE (blocked_at)` on `user_identity`; insert, update, delete on `user_setting` |
| `ticker` | `SELECT` on `app_user (id, timezone, status)`, `user_identity`, `user_setting` |

Cases: A7 (the same `channel` and `external_id` for a second user fails); A15 (`ticker` reads every user's identities,
time zones and settings, and cannot insert, update or delete them, nor read `display_name`); A16 (`app` setting
`status` fails); A17 (`app` insert or delete on `user_identity` fails); a second identity on one channel for one user
fails.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_accounts_schema.py`

## Step 6: Isolation tests for every table `[inline: worker unavailable]`

Files: `tests/seed.py`, `tests/test_isolation.py`, `tests/conftest.py`.

`seed.py` holds one function per table that writes a row for a given user (as superuser), in dependency order. The
tests read the catalog, so a later table is checked without editing them. `schema_migration` is the only exemption.

Cases:

1. A1: for every table and view in `public`, with users A and B seeded, `app` as A sees rows and none of B's. A table
   with no seed function fails the test.
2. A2: with no `app.user_id`, `app` and `owner` get zero rows from every table and view.
3. A4: as B, `app` cannot update, delete, insert as, or reassign anything of A, on every table.
4. A6: every table has `user_id` (`app_user`: `id`) and row security enabled and forced; every view has
   `security_invoker`.
5. Operations B4: `backup` has `SELECT` on every table and sequence, and no write grant.
6. The checks of 4 and 5, run against a table created in a rolled-back transaction without them, report it.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_isolation.py`

## Step 7: The one function that sets the user `[inline: worker unavailable]`

Files: `src/brain/db/session.py`, `tests/test_session.py`.

`connect(dsn)` (autocommit off the transaction blocks, `read committed`) and a context manager `as_user(conn, user_id)`:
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
`DELETE` on `user_identity`. `accounts.py` wraps both.

Cases: a linked active user resolves; an unknown id and a wrong channel give nothing; A11 (a disabled user is not
resolved); A13 (unlinking the only channel is refused); with two channels one is removed and only for the current user;
two concurrent unlinks leave one; `ticker` and `backup` cannot execute either.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_resolver.py tests/test_isolation.py`

## Step 9: Configuration and secrets `[inline: worker unavailable]`

Files: `src/brain/config.py`, `config.example.toml`, `tests/test_config.py`.

`load(required)` reads `config.toml` from the directory in `BRAIN_CONFIG_DIR`. It stops, naming the key and never a
value, on a missing or empty required key, an unreadable or unparsable file, or a directory or file readable by group or
others. The directory may not be inside the repository. `config.example.toml` lists `owner_dsn`, `app_dsn`,
`ticker_dsn`, all empty.

Cases (operations B12): a complete file loads; each failure above stops and names its cause; no message or log record
contains any configured value; the example file holds only empty values.

Test: `uv run pytest -q tests/test_config.py`

## Step 10: Clock `[inline: worker unavailable]`

Files: `src/brain/clock.py`, `tests/test_clock.py`.

`Clock.now()` returns an aware UTC `datetime`. `SystemClock`, and `FixedClock` with `set` and `advance`.

Cases: both return aware UTC; `FixedClock` moves only when told and refuses a naive time; a guard test scans
`src/brain/` (Python and SQL) for `now(`, `today(`, `utcnow`, `current_date`, `current_timestamp` and
`clock_timestamp`, allowing only `clock.py` and `Clock.now()` calls on a passed clock.

Test: `uv run pytest -q tests/test_clock.py`

## Step 11: Settings registry `[inline: worker unavailable]`

Files: `src/brain/settings.py`, `tests/test_settings.py`.

Each module declares `Setting(key, kind, default, module)` with `kind` one of `bool`, `int`, `str`, `time`.
`get(conn, key)` returns the user's row or the default; `set_value(conn, user_id, key, value)` validates and stores;
`reset(conn, key)` deletes the row. All run inside `as_user`. A stored value that no longer validates gives the default
and logs the key. The list of declared settings is readable, for `/ajustes`.

Cases, with test settings: no row gives the default; set then get for each kind; a wrong type is refused; an unknown key
raises; reset returns the default; a second declaration of one key raises; user B does not get user A's value.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_settings.py`

## Step 12: Spanish text file `[inline: worker unavailable]`

Files: `src/brain/texts.py`, `src/brain/text/es.toml`, `tests/test_texts.py`.

Each module declares its keys and their placeholders (`declare("key", "name", ...)`). `render(key, **values)` reads
`es.toml` and refuses an undeclared key or a missing or extra value. `check(declared, file)` lists missing keys, unused
keys and placeholders that differ. The file ships inside the package and is empty until a module adds text.

Cases: `check` reports each of the three problems on fixtures; the real declarations and `es.toml` agree; `render`
fills placeholders and refuses each bad call.

Test: `uv run pytest -q tests/test_texts.py`

## Step 13: Server commands `[inline: worker unavailable]`

Files: `src/brain/admin.py`, `src/brain/__main__.py`, `tests/test_admin.py`.

`python -m brain create-owner --telegram-id <id> --name <name>`, `relink --user <id> --telegram-id <id>` and
`disable --user <id>`, connecting as `owner` with `owner_dsn`.

- `create-owner`: in one transaction, lift forced row security on `app_user` (`NO FORCE`), refuse if any user exists,
  insert the user, restore `FORCE`, then set the user and write the identity. It runs a list of new-user seed functions
  (empty now; phases 2 and 4 add to it) in the same transaction.
- `relink` and `disable` run `as_user` of the given id and fail, saying so, if it matches no user. `relink` replaces the
  Telegram identity and clears `blocked_at`.

Cases: A12 (a second `create-owner` is refused and changes nothing); two concurrent calls make one user; row security is
forced afterwards, also after a failure; a failing seed function leaves no user; `relink` to an id already linked
elsewhere fails; a disabled user is not resolved; output and logs carry no `external_id` or name.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_admin.py tests/test_isolation.py`

## Step 14: Tests on every pull request `[inline: worker unavailable]`

Files: `.github/workflows/test.yml`, `README.md`.

On `pull_request` and on push to `main`: check out, install `uv`, run `bash scripts/pg.sh uv run --locked pytest -q`.
Actions pinned to a commit, `permissions: contents: read`, no secrets. `README.md`: what the project is, the test
command and where the specs are.

This pull request changes a workflow, so `pr-ready` will not pass it: the owner merges it.

Test: `bash scripts/pg.sh uv run --locked pytest -q`
