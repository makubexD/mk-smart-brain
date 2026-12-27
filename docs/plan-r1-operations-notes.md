# Plan: R1 phase 9e, the open notes

Phase 9e of `docs/plan-r1.md`: the notes left for phase 9 under «Notes for later phase plans» that are bugs or small
gaps. Specs: `docs/spec-operations.md`, `spec-availability.md`, `spec-accounts.md`. Branch:
`feat/r1-operations-notes`.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data, tokens and addresses are invented; no secret or personal data in any file (the repository is
  public). No password is printed, logged or put in a command's arguments.
- No test reaches Telegram or Google. No test or script touches the Compose project `brain` or the image tag `live` on
  this machine: tests use a fake `docker`, and `scripts/smoke.sh` uses its own project, tag and temporary directories.
- A step runs its own tests only. The whole suite runs at the finish.

## Decisions made in this plan

**Owner: change any of them here before `/next`.**

| Choice | Value |
|---|---|
| Notice of missing holidays | «No tengo los feriados de {years}: esos días los trato como normales. Agrégalos en PE.csv y actualiza la app.» |
| When it goes | once for each set of missing years, as soon as the owner is not asleep. It can first go on 1 January 2027 |
| A second `BRAIN_HOME` | refused when the project's database container mounts the files of another one |
| A project name ending in `-drill` | refused by every command: `drill` adds the ending itself |
| Two DSNs «naming one database» | same database, `host`, `hostaddr` and `port` as written; one unset and one set differ |

**Not in this phase unless you say so:**

- Splitting `state/`, so that only `jobs`, `bot` and `admin` see the Google token, the plain dump and `rclone.conf`.
  It costs least now, before the app is installed.
- Signing backup copies, so that a forged one is refused.
- Paging for «Día libre» and «Viajes».
- The capture limits and the phrases the rules do not read (the roadmap leaves them as they are).
- `skip_once` voiding the following date's messages (no real sequence reaches it).
- What the roadmap puts before a second user, and in phase 10.

## Step 1: menus do not scan for mentions `[inline: worker unavailable]`

Files: `src/brain/views.py`, `src/brain/view_taps.py`, `tests/test_view_taps.py`.

- `views.linked_in(conn, user_id, item_id) -> list[Item]`: the query of `get_in`'s `linked`, same order; `get_in` uses
  it.
- `views.item_in(conn, user_id, item_id) -> Item`: the item alone, `NotFound` as `get_in`; `get_in` uses it.
- `_link_menu` and `_link` use `linked_in` (after `item_in`, where the item may be gone). `_held` uses `item_in`:
  `people` from `item.people`, the category and project from `item.category_id` and `item.project_id`.
- The screens that show the view keep `get_in`.

Cases: with `views._mentions` replaced by one that raises, the link menu, a link, an unlink and the people, category
and project pickers answer as before; a tap on an item that is gone still says so.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_view_taps.py tests/test_view_reminders.py tests/test_item_view.py
tests/test_views.py`.

## Step 2: «ahora trabajo de 9 a 0» keeps midnight `[inline: worker unavailable]`

Files: `src/brain/read_about.py`, `tests/test_capture_about.py`.

- `_hours` calls `afternoon_end` only when the end's hour is not 0, as `read_answers.hours` does.

Cases: «ahora trabajo de 9 a 0» is 9:00 to 0:00; «de 9 a 00» the same; «de 8 a 5» is still 8:00 to 17:00.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_capture_about.py`.

## Step 3: a closed item's failed messages are not listed `[inline: worker unavailable]`

Files: `src/brain/delivery.py`, `tests/test_delivery_failures.py`.

- `failed_in` leaves out the rows whose item is not open. Rows with no item (the morning check) stay. `pending_in` is
  unchanged. No row is changed or deleted.

Cases: a failed row is listed; after its item is done, or dropped, it is not; reopened, it is again; a failed morning
check is listed.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_delivery_failures.py tests/test_delivery_operations.py`.

## Step 4: memberships in both directions `[inline: worker unavailable]`

Files: `src/brain/db/roles.py`, `tests/test_roles.py`.

- `_check_memberships` reads every `pg_auth_members` row where the member or the granted role is one of the five. The
  only one allowed is `owner` in `resolver` without `admin_option`. The `RoleError` names each other one.

Cases: a fresh setup passes, twice; another role made a member of `app` stops it and is named; `owner` in `resolver`
`WITH ADMIN OPTION` stops it; the existing «app is a member of resolver» case stays.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_roles.py tests/test_setup.py`.

## Step 5: all DSNs name one server `[inline: worker unavailable]`

Files: `src/brain/admin.py`, `tests/test_setup.py`, and the other callers of `database_of` if any compares it.

- `database_config` compares, for each login role's DSN against `superuser_dsn`: the database (`dbname`, else `user`),
  `host`, `hostaddr` and `port`. The `ConfigError` names the DSN's key, never its value.

Cases: the DSNs `init-config` writes pass; another database, another `host`, another `port`, and a `port` written in one
only are each refused; no message holds a password or a host.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_setup.py tests/test_init_config.py`.

## Step 6: `enable` undoes `disable` `[inline: worker unavailable]`

Files: `src/brain/admin.py`, `src/brain/__main__.py`, `tests/test_admin.py`, `README.md`, `docs/spec-accounts.md`.

- `python -m brain enable --user <id>`: `status = 'active'`, answers `enabled user <id>`; «no such user» as `disable`.
  The README's `admin` row and the spec's «Disable» paragraph name it.

Cases: a disabled user is resolved again after `enable`; `enable` on an active user succeeds and changes nothing; an
unknown or malformed id exits 1.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_admin.py`.

## Step 7: missing holiday years reach the owner `[inline: worker unavailable]`

Files: `src/brain/holiday_notice.py` (new), `src/brain/lost_updates.py`, `src/brain/bot.py`, `src/brain/layout.py`
(declares the key), `src/brain/text/es.toml`, `tests/test_holiday_notice.py` (new), `tests/test_texts.py`.

- After a good poll's updates, as the lost-updates notice does and with its rules for who, when and which failures keep
  or drop it (share `lost_updates.tell_owner`, do not copy it): take `holidays.missing_years(holidays, today)` in the
  owner's zone. If it is not empty and differs from `holidays_told` in `bot.json`, send the text of the table above,
  `{years}` as «2028» or «2027 y 2028». Once sent, or dropped for a refusal, write `holidays_told`.

Cases: a year missing, owner awake: one message naming it; the next poll, and a restart: none; asleep: none, then one
on waking; a failed send: sent on the next poll; a further year missing: one more message; no year missing: none, and
nothing written; no owner: none; a render error: logged by type, the poll completes.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_holiday_notice.py tests/test_lost_updates.py tests/test_texts.py
tests/test_bot_updates.py`.

## Step 8: `deploy.sh`, the plain runs and `download/` `[inline: worker unavailable]`

Files: `scripts/deploy.sh`, `tests/test_deploy_script.py`.

- Both plain `docker run` calls (`init-config`, `rclone`) get `--cap-drop ALL --security-opt no-new-privileges`.
- `require_configuration` asks for `state/` always and for `download/` only when the command is `rclone`.

Cases: both runs carry the two options; with no `download/`, `stop`, `status`, `logs`, `restart`, `install` and
`update` go on, and `rclone` is refused naming it; with no `state/`, every command but `init` is refused.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_deploy_script.py`.

## Step 9: `deploy.sh` does not take over another installation `[inline: worker unavailable]`

Files: `scripts/deploy.sh`, `tests/test_deploy_script.py`, `scripts/smoke.sh` only if it needs it.

- A `BRAIN_PROJECT` ending in `-drill` is refused before anything runs.
- For `init`, `install`, `update`, `recover`, `admin`, `restart` and `stop`: if the project has a `db` container and the
  source of its `/config` mount is not `$BRAIN_HOME/config/db`, stop and name both folders. It runs before any build,
  write or change. A `docker` that cannot answer stops the command too.

Cases: each listed command is refused with another home's container, with only read calls made to `docker`; with no
container, or one of this home, they run as before; `status`, `logs` and `drill` are not checked; `BRAIN_PROJECT=x-drill`
is refused for `install` and `drill`; an unset one still makes `drill` use `brain-drill`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_deploy_script.py`.

## Step 10: updates of the pinned images `[inline: worker unavailable]`

Files: `.github/dependabot.yml` (new).

- Weekly entries for `docker` and `docker-compose` at `/`, and `github-actions` at `/`. Check the ecosystem names and
  that digest pins are updated against GitHub's current documentation first.

Test: `python3 -c "import yaml; yaml.safe_load(open('.github/dependabot.yml'))"`, or `uv run python` if PyYAML is only
there.

## Step 11: the specs and the roadmap `[inline: worker unavailable]`

Files: `docs/spec-operations.md`, `docs/spec-availability.md`, `docs/plan-r1.md`, `README.md`.

- Write into the specs what this phase decided: the notice and when it goes, what `deploy.sh` refuses, Dependabot.
- In the roadmap, mark 9e done, and remove or mark as settled each note these steps closed; keep the open ones, each
  with whether it waits for the owner, phase 10 or a second user.

Test: none; read the diff.
