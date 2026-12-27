# Plan: R1 phase 10b, API keys, process and reading

Phase 10b of `docs/plan-r1-api.md`. Spec: `docs/spec-api.md` sections 2 to 5, 7, 8 and 6 (the second group).
Branch: `feat/r1-api-reading`. Acceptance: R1-R3, R4 (reads), R10, R11, R12, R13.

At the end the owner can make a key, start the `api` service and read the items, money and lists with it. Nothing is
written through the API yet.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. A step runs its own tests only; the whole suite runs at the finish.
- Data is invented; the repository is public. No `now()` in SQL.
- An endpoint calls an operation; a rule lives in a plain module, never only in `api` or a Telegram module.
- Logs never hold a key, a body, a query string, a title, an amount or a phone number.
- `uv run ruff check` and `ruff format --check` pass on the changed files. `Depends` goes inside `Annotated`.

## Decisions made in this plan

**Owner: change any of them here before `/next`.**

| Choice | Value |
|---|---|
| The `api_request` table | made in 10c: nothing reads it before the first write |
| Mentions in `GET /items/{id}` | included only if step 12's measure is within 0.3 s with 2000 open items; else left out and noted in the roadmap |
| `limit`, `offset` | `api.toml`: `list_limit` 50, `list_limit_max` 200. A larger `limit` is 422 |
| Other `api.toml` values | `body_limit_bytes` 65536, `connect_timeout_seconds` 10, `statement_timeout_seconds` 30, `lock_timeout_seconds` 10, `docs` false |
| Home network address | one IPv4 address. IPv6, names, `0.0.0.0` and every other form are refused |
| Command that applies `network.env` | `deploy.sh network` |
| Address `jobs` asks | the constant `http://api:8765/health`, only when `ping_api` is set |
| Key names | 1 to 40 characters, trimmed, one line |
| Statuses spec section 4 does not list | a body above the limit is 413; an unknown path or method is 404 |
| An installation without `config/api/` | not handled: the app is not installed anywhere yet |

## The Telegram screen (step 4)

**Owner: change the words here before `/next`.** «Llaves de la API» is a new last button of `/ajustes`, shown to the
owner only. Dates are written as the bot writes dates.

```
Llaves de la API

casa · ve privados
Creada el sáb 19 dic · usada hoy 08:15
[Revocar casa]

visa
Creada el lun 21 dic · sin usar
[Revocar visa]

[Volver]
```

With none: «No hay llaves. Se crean en la terminal de la máquina.». A tap on «Revocar casa» turns the message into:

```
¿Revocar la llave «casa»? Lo que la use dejará de entrar.

[Sí, revocar] [No]
```

«Sí, revocar» redraws the list; «No» does too. A tap on a key that is already revoked answers as other old buttons do.
No key or part of one is ever shown.

## Step 1: the `api_key` table `[inline: worker unavailable]`

Files: `src/brain/migrations/0021_api_key.sql` (new), `tests/seed.py`, `tests/test_api_key_schema.py` (new),
`tests/test_roles.py`.

- Table `api_key` as spec section 2: `id`, `user_id`, `name`, `key_hash bytea`, `can_see_private`, `created_at`,
  `last_used_at`, `revoked_at`. Row security forced, as every per-user table. `key_hash` unique; `(user_id, name)` unique
  where `revoked_at IS NULL`.
- Grants: `app` selects every column but `key_hash` and updates only `last_used_at` and `revoked_at`. A trigger refuses
  clearing or changing a set `revoked_at`, and any change of `can_see_private`. `owner` inserts.
- `resolve_api_key(hash bytea)` returns `(user_id, key_id, can_see_private)` of a key that is not revoked, of an active
  user. `SECURITY DEFINER`, owned by `resolver` by the steps of `0019_owner_id.sql`, `resolver` gets `SELECT` on the
  table, `EXECUTE` to `app` only.
- A key row in `seed.py`, so the isolation tests cover the table. `test_roles.py` gains `("api_key", "SELECT")` in the
  exact grants of `resolver`: a table grant, never a column one.

Cases (R12, R2): `app` cannot insert, read `key_hash`, change `can_see_private` or undo a revocation; the function finds
a live key, not a revoked one, not a disabled user's; `ticker` cannot call it; `check_row_security` finds nothing.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_key_schema.py tests/test_isolation.py tests/test_roles.py tests/test_resolver.py tests/test_migrate.py tests/test_restore.py`.

## Step 2: keys as plain functions `[inline: worker unavailable]`

Files: `src/brain/api_keys.py` (new), `tests/test_api_keys.py` (new).

- `new_key()`: `brain_` and `secrets.token_urlsafe(32)`. `hash_of(key)`: SHA-256. `well_formed(key)`: the prefix, the
  length and the base64url characters.
- `create_in(conn, user_id, at, name, can_see_private) -> str` (the key; `ValueError` for a bad or taken name),
  `list_in` (live keys by name, no hash), `find_in(conn, user_id, name)`, `revoke_in(conn, user_id, at, key_id)`
  (`NotFound` when not live), `resolve(conn, key)` (no query when not well formed),
  `touch_in(conn, user_id, at, key_id)`: writes `last_used_at` only when it is empty or older than one minute.

Cases: a made key resolves and only its hash is stored; a taken name refused, a revoked one free again; a malformed key
makes no query (a connection that fails if used); two touches in a minute write once; revoking twice is `NotFound`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_keys.py`.

## Step 3: the terminal commands `[inline: worker unavailable]`

Files: `src/brain/admin.py`, `src/brain/__main__.py`, `scripts/deploy.sh` (usage text), `tests/test_admin.py`.

- `create-api-key --name N [--private]`, `list-api-keys`, `revoke-api-key --name N`. The owner is found with `owner_id`
  through `app_dsn`; only the insert uses `owner_dsn`. The new key is printed once, with a line saying it is not shown
  again; it is never logged.
- `list-api-keys` prints name, «private» or not, created and last used.

Cases: each command; no owner; a taken name; an unknown name; the key is in the output of `create` only.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_admin.py`.

## Step 4: «Llaves de la API» in Telegram `[inline: worker unavailable]`

Files: `src/brain/callbacks.py`, `src/brain/settings_taps.py`, `src/brain/settings_text.py`,
`src/brain/text/es.toml`, `src/brain/bot.py`, `tests/test_api_key_screen.py` (new), `tests/test_callbacks.py`.

- The screen above, with its own callback code. Every tap checks `accounts.owner_id` again, as `backup_taps.tap` does,
  and revokes through `api_keys.revoke_in`. A callback with a key id fits in Telegram's 64 bytes.
- `ChatHandlers.tap` in `bot.py` gets the new code, or every tap answers as gone. `test_callbacks.py` gains it in the
  list of codes and its longest form (action and key id) in `LONGEST`.

Cases: the button only for the owner; a tap of another user does nothing; the list with and without keys; revoke asks
first, «No» keeps it, «Sí» revokes; an old button answers as gone; no hash or key in any text.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_key_screen.py tests/test_settings_screen.py tests/test_callbacks.py tests/test_texts.py tests/test_screen_text.py`.

## Step 5: the two dependencies and the settings `[inline: worker unavailable]`

Files: `pyproject.toml`, `uv.lock`, `api.example.toml` (new), `src/brain/api/__init__.py` and
`src/brain/api/settings.py` (new), `src/brain/init_config.py`, `src/brain/config.py`, `.gitignore`,
`tests/test_api_settings.py` (new), `tests/test_init_config.py`.

- `uv add fastapi uvicorn` (no extras). `uv run pip-audit` is clean.
- `api.toml`: `app_dsn` and the values of the table above. Numbers that count things must be whole.
  `config.load_flags` reads `docs` (`load_numbers` refuses a boolean). Optional values are comments in the example:
  `test_config.py` wants every other key empty.
- `.gitignore` gains `api.toml` and `network.env`: the repository is public.
- `init-config` writes `config/api/api.toml`.

Cases: defaults; a missing `app_dsn`; a fraction or a number out of range refused; `list_limit` above the maximum
refused; `docs` not a boolean refused; `init-config` writes the file with a generated password.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_settings.py tests/test_init_config.py tests/test_config.py`.

## Step 6: the app and `/health` `[inline: worker unavailable]`

Files: `src/brain/api/app.py` and `src/brain/api/database.py` (new), `src/brain/__main__.py`, `tests/api_client.py`
(new: a client over `create_app`, with `httpx`), `tests/test_api_app.py` (new).

- `create_app(connect, clock, settings)`. `/docs`, `/redoc` and `/openapi.json` only when `docs` is true.
- Every error is `{"error": "<code>"}`: our exceptions mapped as spec section 4, and the framework's own answers for a
  bad value, an unknown path or method and an unexpected error replaced. No input, `loc` or database text.
- A body above the limit is refused before it is read.
- No cross-origin headers (spec section 8): a web page cannot use the API.
- `database.py`: a per-request opener, one connection per request, with `connect_timeout`, `lock_timeout` and `statement_timeout`. The probe
  routes of this step use it directly; the auth dependency of step 7 calls it once the key is well formed, and
  `touch_in` and `database.run(request, work)` use that same connection. `run` retries a deadlock once, then 503; a lock or statement timeout, or no connection, is 503.
- `python -m brain api`: `uvicorn` on port 8765, all addresses inside the container (`# noqa: S104` with the reason),
  access log off. One function builds the server's configuration, for the command and the test. One log line a request: user id, key id, method, route pattern, status.
- No traceback is logged. Starlette can raise again after a handler answered: catch in our own outermost middleware if
  the test shows one.

Cases (R10), with probe routes the test adds (10b has none that takes a body): `/health` with no key says only that it
is up; a bad body, a bad UUID in a path, an unknown path, a too
large body, and a database error whose message quotes a value: the answer and every log record (`caplog`, `uvicorn`'s
loggers included) hold none of the input, the database text or a traceback; a deadlock once is retried, twice is 503;
no connection is 503; a request with `Origin`, and an `OPTIONS` preflight, get no `Access-Control-*` header. One test starts `uvicorn.Server` with that configuration on a free local port, sends a query
string and a request that raises, and finds neither in the captured output.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_app.py`.

## Step 7: the bearer key `[inline: worker unavailable]`

Files: `src/brain/api/auth.py` (new), `src/brain/api/app.py`, `tests/test_api_auth.py` (new).

- One dependency on every `/v1` route: `Authorization: Bearer <key>` gives `(user_id, key_id, see_private)`; else 401
  with one body. A malformed key asks no database. `touch_in` in its own transaction. The user comes from the key only,
  set with `as_user`.

Cases (R1, R2): none, another scheme, malformed (no connection made), wrong, revoked, a disabled user: the same 401
body; a good key passes and `last_used_at` is written once a minute; no log record holds the key.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_auth.py`.

## Step 8: `/today` and `/items` `[inline: worker unavailable]`

Files: `src/brain/api/items.py` and `src/brain/api/shapes.py` (new), `src/brain/api/app.py`,
`src/brain/lists.py`, `tests/test_api_lists.py` (new).

- `GET /v1/today`: `views.today_in` and `count_today_in`, `without_held=True`.
- `GET /v1/items`: `state` (`open`, `done`, `dropped`), `category_id`, `project_id`, `person_id`, `from` and `to` (both
  or none), `limit`, `offset`; `without_held=True`. Each filter id goes through
  `lists.require_visible_entry_in`, for every key: an unknown or foreign id is 404, not an empty list. It gains
  `see_private: bool = False` (today's behaviour); True checks only that the entry exists.
- Answer: `{"items": [...], "total": n, "limit": l, "offset": o}`; an item has `id`, `version` (`updated_at`), `title`,
  `state`, `dates`, `urgent`, `private`, `overdue`, `category_id`, `project_id`, `people`.
- Dates `YYYY-MM-DD`, instants with an offset.

Cases: each filter; limit, offset and total; one of `from`/`to` alone, a range backwards, an unknown state, a `limit`
above the maximum: 422; the private item absent without `--private` and present with it; a filter by a hidden name 404; an
unknown or another user's filter id 404 with `--private` too.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_lists.py`.

## Step 9: one item and its history `[inline: worker unavailable]`

Files: `src/brain/api/items.py`, `src/brain/api/shapes.py`, `src/brain/messages.py`,
`src/brain/occurrences.py`, `tests/test_api_item.py` (new).

- `GET /v1/items/{id}`, one transaction: the version first, then what `screens.item_view_in` reads: `views.get_in`
  with `overdue` from `views.is_overdue`, `ledger.balance_in` only when `has_money_in`, `follow_up.rhythm_in` (pace,
  repeat, turns, on-ignore, awaited id), `next_reminder_in`, `snooze_choices_in` and the unpaid dates, those three
  for an open item only. Unpaid dates never come from `follow_up.owed_in`, which locks the item: `messages._owed` moves
  to `occurrences` with that note, and both use it, after the visibility check; the module's
  «the caller holds the item's lock» excepts it. `moment` and `needs_home` from `calendar_store.item_rules_in`.
- Each person has role, name and contact links (`contact_links.links` with the `default_country_code` setting; a private
  item's links have no text). Move the lookup of phone and username out of `messages._links` into a function both use.
- `GET /v1/items/{id}/history`, in this order: `views.item_in` with `see_private` (404), `has_money_in` (409 without
  money), `ledger.history_in`. `has_money_in` checks no visibility, so it never goes first.
- Money is a decimal string with its currency, never a float.

Cases: a plain item, money, a repeating bill with unpaid dates, a wait; 404 for a private item, another user's and an
unknown id, both routes, a private item without money included; a private linked or awaited item is left out; amounts are JSON strings; contact links.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_item.py tests/test_messages.py`.

## Step 10: money and the lists `[inline: worker unavailable]`

Files: `src/brain/money_actions.py`, `src/brain/screens.py`, `src/brain/api/money.py` and
`src/brain/api/lists.py` (new), `src/brain/api/app.py`, `tests/test_api_money.py` (new),
`tests/test_money_actions.py`, `tests/private_data.py`.

- Move what `screens._money` and `screens._held` work out into `money_actions`: `summary_in` (totals without held money
  and without zero sums, and the ids with no amount) and `held_in` (each held balance with its person's name, else the
  title); both take `see_private`. The bot calls them; its tests do not change.
- `GET /v1/money`: `totals` (direction, currency, amount), `without_amount` (ids) and `open` (`open_balances_in` without
  held, paged). `GET /v1/money/held`, paged.
- `GET /v1/categories`, `/projects`, `/people`: `lists.entries_in`, unarchived, paged; people with phone, username and
  note.

- `private_data.add_held(conn, user_id, at, data)`, new: a held item of each side. It returns the two held item ids; the
  hidden one is private and uses `data.hidden.person`. `make` does not change, since `test_private_reads.py` compares
  its exact sums.

Cases: held and zero sums left out; the private money, held money and names absent without `--private`, present with it.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_money.py tests/test_money_actions.py tests/test_money_screens.py tests/test_screens.py`.

## Step 11: the acceptance tests `[inline: worker unavailable]`

Files: `tests/test_api_acceptance.py` (new).

- R3: two seeded users; each key sees only its rows, and 404 for the other's ids.
- R4: one table of every `GET /v1` route and what of `private_data` (with `add_held`) it must not return. A route of `app.routes` that is
  not in the table fails the test, so a new read cannot forget the filter.
- R13: «Sí, revocar» through the bot, then the next request with that key is 401.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_api_acceptance.py tests/test_private_reads.py`.

## Step 12: the cost of mentions `[inline: worker unavailable]`

Files: `scripts/measure_item_view.py` (new), `src/brain/views.py`, `src/brain/api/items.py`,
`src/brain/api/shapes.py`, `tests/test_api_item.py`, `tests/test_api_acceptance.py`, `docs/plan-r1-api.md`.

- `views.get_in` always reads every open item for mentions, so first it gains `with_mentions: bool = True`.
- Seed 2000 open items with notes into a disposable database and time `GET /v1/items/{id}` (median of 20). At most
  0.3 s: `mentions` (ids, private ones filtered) is added to the answer, with its cases and its R4 entry. More: the API
  passes `with_mentions=False`, measure again, and note in `plan-r1-api.md` that words need indexing. Put both numbers
  in the commit message.

Test: `bash scripts/pg.sh uv run python scripts/measure_item_view.py`, then
`bash scripts/pg.sh uv run pytest -q tests/test_api_item.py tests/test_api_acceptance.py tests/test_views.py`.

## Step 13: the Compose service `[inline: worker unavailable]`

Files: `compose.yaml`, `scripts/compose.offline.yaml`, `scripts/smoke.sh`, `tests/test_compose.py`.

- Service `api`: the app image, `command: [api]`, `config/api` mounted read only and nothing else, `environment` with
  `BRAIN_CONFIG_DIR` only (the shared one names `/state`), networks `data` and a new `api`, which is its own.
- `ports: "${BRAIN_API_ADDRESS:-127.0.0.1}:${BRAIN_API_PORT:-8765}:8765"`. Offline, the `api` network is internal.
- `admin` gets `logging: {driver: none}`: `create-api-key` prints the key there, and Docker must not keep it. The output
  still reaches the terminal; `smoke.sh` runs `admin create-api-key` and finds `brain_` in it. (Nothing is installed, so
  no key is made between step 3 and this.)

Cases (R11): only `api` publishes, on `127.0.0.1:8765` by default; it mounts no `state`; only it and no other service is
on `api`; `admin` logs nowhere.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_compose.py`, then `bash scripts/smoke.sh`.

## Step 14: `deploy.sh` and the home network `[inline: worker unavailable]`

Files: `scripts/deploy.sh`, `tests/test_deploy_script.py`, `scripts/smoke.sh`, `README.md`,
`docs/spec-operations.md`.

- `$BRAIN_HOME/network.env`, optional: `BRAIN_API_ADDRESS=<IPv4>` and `BRAIN_API_PORT=<1-65535>`. Read line by line
  against a strict pattern, **never sourced**; anything else, `0.0.0.0` included, is refused before Docker runs. The
  script always exports both variables, `127.0.0.1` and `8765` when the file sets none, so neither the shell nor a
  `.env` in the checkout can set them.
- `deploy.sh network`: `require_installed` and `refuse_another_home`, then
  `compose up -d --force-recreate --no-deps api`. In the usage text, the command `case`, `CHECKED` of the tests, and the
  list of guarded commands in `spec-operations.md` section 2.
- `api` never runs during a migration: it is stopped with the other services before `set_up_and_start`, and in
  `report_stopped` and `finish_with_install`.
- One `start_api_or_warn` in `install`, `update` and `recover`, after their `EXIT` trap is cleared, inside an `if`: a
  failed `api` never fails the command. It checks each command's status itself (`set -e` is off under an `if`) and
  never calls `fail_service`, which exits.
- `smoke.sh`: after `install`, `api` runs with no restart and `http://api:8765/health` answers from `jobs`. After each `init`,
  and before `install` or `recover`, `smoke.sh` writes that home's `network.env` with its own `BRAIN_API_PORT` (the
  script overrides an exported one). This proves `api` answers inside Docker, not that the port is published.
- `status`, `logs`, `restart` and `stop` cover `api`. `require_configuration` names `config/api/api.toml`.
- README: making a key, trying it with `curl`, the home network switch, and beside it that the key travels as plain
  HTTP and that Docker's published ports are not filtered by `ufw`.

Cases: `api` stopped before `migrate` and still stopped after a failed one; `recover` starts it; a `.env` cannot move
the address; no file; a good file; each refused form (`0.0.0.0`, `::`, a name, a shell command, an extra key, port 0); `update`
stays successful with a warning both when `api`'s `up` fails and when `api` restarts.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_deploy_script.py`, then
`bash scripts/smoke.sh`.

## Step 15: `ping_api` `[inline: worker unavailable]`

Files: `src/brain/jobs.py`, `jobs.example.toml`, `tests/test_jobs.py`, `tests/test_config.py`,
`README.md`, `docs/spec-operations.md`.

- Optional `ping_api`, checked like the other addresses. `test_config.py` compares the whole jobs example, so it and the
  address tests beside it gain the key. The README's list of checks to create gains it.
- Each pass asks `/health` and pings good or `/fail`, held back
  for `stale_minutes` after a start, as `telegram` is. `vivo` does not change.
- `spec-operations.md`: the `api` row in sections 2 and 5 and `ping_api` in section 7.

Cases: no address, nothing asked; up pings good; down, a wrong body or a timeout pings `/fail`; held back at start;
`vivo` good with `api` down.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_jobs.py tests/test_config.py`.

## Finish

- Full review with the security auditor (keys, auth, input, deployment), then `bash scripts/check.sh` and the whole
  suite in the background (about 25 minutes).
- Mark 10b done in `plan-r1-api.md` and update the project memory.
- Owner then: try it with Home Assistant and a script, on the installed app or a disposable copy with no real data.
