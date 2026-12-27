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
| When it goes | once for each missing year, as soon as the owner is not asleep. It can first go on 1 January 2027 |
| Mention scans | a menu tap scans once, not twice: the view it redraws still scans |
| Image updates not offered | a new major `postgres`, and a new major or minor `python` |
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

## Step 1: one mention scan per menu tap, not two `[inline: worker unavailable]`

Files: `src/brain/views.py`, `src/brain/view_taps.py`, `src/brain/view_money.py`, `src/brain/item_taps.py`,
`tests/test_view_taps.py`.

- `views.linked_in(conn, user_id, item_id) -> list[Item]`: the query of `get_in`'s `linked`, same order; `get_in` uses
  it.
- `views.item_in(conn, user_id, item_id) -> Item`: the item alone, `NotFound` as `get_in`; `get_in` uses it.
- `_link_menu` and `_link` use `linked_in` (after `item_in`, where the item may be gone). `_held` uses `item_in`:
  `people` from `item.people`, the category and project from `item.category_id` and `item.project_id`.
  `view_money._keeps_in` and `item_taps.held_open_in` use `item_in` too (people's names by `lists.entries_in`).
- `screens.item_view_in`, which shows and redraws the view, keeps `get_in`.

Cases: with `views._mentions` counted, the link menu, a link, an unlink and each of the people, category and project
pickers call it exactly once, and their keyboards and texts are as before; a tap on an item that is gone still says so.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_view_taps.py tests/test_view_reminders.py tests/test_item_view.py
tests/test_views.py tests/test_view_money.py tests/test_tap_done.py tests/test_money_screens.py`.

## Step 2: «ahora trabajo de 9 a 0» keeps midnight `[inline: worker unavailable]`

Files: `src/brain/read_about.py`, `src/brain/read_answers.py`, `tests/test_capture_about.py`.

- The midnight rule moves into `afternoon_end` (an end of hour 0 is as written), and `hours` drops its own copy.
- `_schedule` gives no `Week` when start and end are equal, so nothing is offered that cannot be saved.

Cases: «ahora trabajo de 9 a 0» is 9:00 to 0:00; «de 9 a 00» the same; «de 8 a 5» is still 8:00 to 17:00; «de 0 a 0»
and «de 13 a 13» offer no hours.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_capture_about.py tests/test_read_answers.py tests/test_answers.py`.

## Step 3: a closed item's failed messages are not listed `[inline: worker unavailable]`

Files: `src/brain/delivery.py`, `tests/test_delivery_failures.py`.

- `failed_in` leaves out, in its SQL and before `LIMIT`, the rows whose item is not open. Rows with no item (the morning check) stay. `pending_in` is
  unchanged. No row is changed or deleted.

Cases: a failed row is listed; after its item is done, or dropped, it is not; reopened, it is again; a failed morning
check is listed; with 100 failed rows of done items and one of an open item, the open one is listed.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_delivery_failures.py tests/test_delivery_operations.py`.

## Step 4: memberships in both directions `[inline: worker unavailable]`

Files: `src/brain/db/roles.py`, `tests/test_roles.py`.

- `_check_memberships` reads every `pg_auth_members` row where the member or the granted role is one of the five. The
  only one allowed is `owner` in `resolver` with neither `admin_option` nor `inherit_option`. The `RoleError` names
  each other one; that pair with an option is named as `owner is a member of resolver WITH ADMIN OPTION` (or
  `INHERIT OPTION`).

Cases: a fresh setup passes, twice; another role made a member of `app` stops it and is named; `owner` in `resolver`
`WITH ADMIN OPTION` stops it with that text; the existing «app is a member of resolver» case stays.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_roles.py tests/test_setup.py`.

## Step 5: all DSNs name one server `[inline: worker unavailable]`

Files: `src/brain/admin.py`, `tests/test_setup.py`, `docs/spec-accounts.md`.

- `database_config` compares, for each login role's DSN against `superuser_dsn`: the database (`dbname`, else `user`),
  `host`, `hostaddr` and `port`. The `ConfigError` says «different servers or databases» and names the DSN's key, never
  its value. `restore.py` only reads the name from `database_of`: unchanged. It does call `database_config`, so `drill`
  and `recover` refuse the same.
- In `test_a_bad_dsn_is_named_and_not_shown`, the «unreachable» case gives every DSN `port=1` and asserts «could not
  connect»; the «other database» case changes `dbname` only.

Cases: the DSNs `init-config` writes pass; another database, another `host`, another `port`, and a `port` written in one
only are each refused; no message holds a password or a host.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_setup.py tests/test_init_config.py tests/test_restore.py`.

## Step 6: `enable` undoes `disable` `[inline: worker unavailable]`

Files: `src/brain/admin.py`, `src/brain/__main__.py`, `tests/test_admin.py`, `README.md`, `docs/spec-accounts.md`,
`scripts/deploy.sh` (its usage text).

- `python -m brain enable --user <id>`: `status = 'active'`, answers `enabled user <id>`; «no such user» as `disable`.
  The README's `admin` row and the spec's «Disable» paragraph name it.

Cases: a disabled user is resolved again after `enable`; `enable` on an active user succeeds and changes nothing; an
unknown or malformed id exits 1.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_admin.py`.

## Step 7: missing holiday years reach the owner `[inline: worker unavailable]`

Files: `src/brain/holiday_notice.py` (new), `src/brain/bot.py`, `src/brain/layout.py` (declares the keys),
`src/brain/text/es.toml`, `tests/test_holiday_notice.py` (new), `tests/test_texts.py`, `tests/test_bot_updates.py`.

- After a good poll's updates, only with a `record`, after `backup_notices.send` and before `sign_in.step`.
- First, without the database: return if no year is missing, or all are in `holidays_told`, for each of the UTC days
  before, of and after now.
- Then `lost_updates.tell_owner` (who, when, which failures keep or drop it), with its own wait key
  `holidays_not_before`. Inside `text_for`: the years missing for today in the owner's zone; none of them new, then
  None; else the text of the table above, naming every missing year. A malformed `holidays_told` counts as empty.
- Once sent, or dropped for a refusal, add the years used to `holidays_told` and clear `holidays_not_before`.
- `{years}` is «2028», or two years joined by a text of its own in `es.toml` (`bot.holidays_two`, «2027 y 2028»).
- The `make` fixture of `tests/test_bot_updates.py` passes holidays with a row in 2026 and one in 2027, so that other
  tests get no notice; the new tests set `loop.holidays`. An empty map is no special case in the code.

Cases: a year missing, owner awake: one message naming it; the next poll, and a restart: none, and `accounts.owner_id`
is not called; asleep: none, then one on waking; a failed send: sent on the next poll; a 429 with `retry_after`: nothing
until it passes; told 2027, 2028 goes missing too: one more message; told 2028 and 2029, 2028 added: none; no year
missing: none, and nothing written; no owner: none; a render error: logged by type, the poll completes.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_holiday_notice.py tests/test_lost_updates.py tests/test_texts.py
tests/test_bot_updates.py tests/test_bot_state.py tests/test_backup_notices.py tests/test_backup_now.py
tests/test_signin_chat.py`.

## Step 8: `deploy.sh`, the plain runs and `download/` `[inline: worker unavailable]`

Files: `scripts/deploy.sh`, `tests/test_deploy_script.py`.

- Both plain `docker run` calls (`init-config`, `rclone`) get `--cap-drop ALL --security-opt no-new-privileges`,
  right after `--user`. The tests that assert their exact arguments change with them.
- `require_configuration` asks for `state/` always and for `download/` only when the command is `rclone`.

Cases: both runs carry the two options; with no `download/`, `stop`, `status`, `logs`, `restart`, `install` and
`update` go on, and `rclone` is refused naming it; with no `state/`, every command but `init` is refused.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_deploy_script.py`.

## Step 9: `deploy.sh` does not take over another installation `[inline: worker unavailable]`

Files: `scripts/deploy.sh`, `tests/test_deploy_script.py`.

- A `BRAIN_PROJECT` ending in `-drill` is refused at the top, before `drill` adds its own ending.
- For `init`, `install`, `update`, `recover`, `admin`, `restart` and `stop`, after the local refusals (configuration,
  `installed`, `recovering`) and before `mkdir`, `volume ls` and `build`: `id=$(compose ps -aq db) || die …`; empty
  means no container; else `docker inspect` (`|| die …`) prints the `Source` of the mount whose `Destination` is
  `/config`. Not `inspect_service`, which cannot tell «no container» from a failure.
- If it is not `$BRAIN_HOME/config/db`, stop, name both folders and say: «if you moved the folder, run
  `docker compose -p <project> --profile admin down`, then this again». No `-v`: the volume stays.
- The fake `docker` answers that mount with `$BRAIN_HOME/config/db` unless told otherwise. The tests that assert the
  exact calls of a checked command expect the two added reads, or assert `changes()`.
- shortcut: a volume with no container (after `down`) is not checked, and another project with no `BRAIN_TAG` still
  builds over the image `live`. Both go in the roadmap's notes (step 11).

Cases: each listed command is refused with another home's container, with only read calls made to `docker`; the message
holds the `down` command and no `-v`; `ps` failing and `inspect` failing each stop it; with no container, or one of this
home, it runs as before; `status`, `logs` and `drill` are not checked; `BRAIN_PROJECT=x-drill` is refused for `install`
and `drill`; an unset one still makes `drill` use `brain-drill`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_deploy_script.py`.

## Step 10: updates of the pinned images `[inline: worker unavailable]`

Files: `.github/dependabot.yml` (new), `scripts/pg.sh`, `tests/test_compose.py`.

- Weekly entries for `docker`, `docker-compose` and `github-actions` at `/`. Ignore `version-update:semver-major` for
  `postgres` (a 17 data volume does not start on 18, and the image has `postgresql-client-17`), and major and minor for
  `python`. Check the ecosystem names, digest pins and how `brain-app:${BRAIN_TAG:-live}` is treated against GitHub's
  current documentation first.
- `scripts/pg.sh` reads the PostgreSQL image from `compose.yaml` instead of holding the digest, which Dependabot would
  not edit; `test_the_database_image_is_the_tests_one` checks that.

Cases: the test passes, and fails if `pg.sh` names an image of its own; `pg.sh` starts that image.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_compose.py`, and
`uv run python -c "import yaml; yaml.safe_load(open('.github/dependabot.yml'))"` if PyYAML is there. After the merge,
check on GitHub that all three entries ran.

## Step 11: the specs and the roadmap `[inline: worker unavailable]`

Files: `docs/spec-operations.md`, `docs/spec-availability.md`, `docs/spec-delivery.md` (what `failed` lists),
`docs/spec-accounts.md`, `docs/plan-r1.md`, `README.md`.

- Write into the specs what this phase decided: the notice and when it goes, what `deploy.sh` refuses, Dependabot.
- In the roadmap, mark 9e done, and remove or mark as settled each note these steps closed; keep the open ones, each
  with whether it waits for the owner, phase 10 or a second user. The `failed` note is under «Left by phase 6».
  Add the two gaps of step 9.

Test: none; read the diff.
