# mk-smart-brain

A second brain used mainly from a phone: dates, bills, tasks and money owed either way. It keeps reminding until a
thing is done. The bot speaks Spanish. In progress: release 1.

## Running it

The app runs on one machine at home with Docker Compose. It needs Linux, git and
[Docker Engine](https://docs.docker.com/engine/install/) with the Compose plugin, usable by your own user (the script
refuses to run as root). Everything is done with `scripts/deploy.sh`, and the app's files live in `~/brain`, outside any
repository (`BRAIN_HOME` changes where).

| `bash scripts/deploy.sh …` | Does |
|---|---|
| `init` | builds, makes `~/brain` with generated passwords, never over an existing one |
| `install` | first start: database, roles, migrations, processes |
| `admin <command>` | `create-owner`, `relink`, `disable`, `enable`, `backup` and the like |
| `update` | after `git pull`: build, back up, migrate, restart |
| `network` | restart `api` with the address in `~/brain/network.env` |
| `status`, `logs`, `restart [service]`, `stop [service]` | the running services |
| `drill <copy> <key>` | a restore test, apart from the running app |
| `recover <copy> <key>` | the real restore, on a new machine |
| `rclone <arguments>` | `rclone` with the app's account file |

### 1. Prepare the machine, once

```sh
sudo systemctl enable docker      # the app starts when the machine does
sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
sudo timedatectl set-ntp true     # keep the clock right
```

In the BIOS, set the machine to power on again after a power cut.

### 2. Create the bot and find your id

In Telegram, open `@BotFather`, send `/newbot`, choose a name and a username ending in `bot`, and keep the token it
gives. The token controls the bot: it goes only in the files below, never in the repository or a chat.

`create-owner` needs your Telegram id, which is a number, not the `@username`. Find it **before** `install`, since a
running bot takes the updates: send your new bot a word of your own, run this, and take `message.from.id` of the message
whose `text` is that word:

```sh
read -rs TOKEN   # paste the token; it is not shown or kept in the history
# The address goes on standard input, so the token is not in the process list.
printf 'url = "https://api.telegram.org/bot%s/getUpdates"\n' "$TOKEN" | curl -s --config -
unset TOKEN
```

### 3. Write the configuration

```sh
bash scripts/deploy.sh init
```

It makes `~/brain` and writes the database passwords for you. Then fill these, under `~/brain/config`, by hand or with
two scripts that hide what you type: `python3 scripts/telegram_token.py` stores the bot token in both files and shows your
Telegram id (so it also does step 2), and `python3 scripts/config_values.py` asks for the Google client of step 5 and the
check addresses.

| File | Fill in |
|---|---|
| `bot/bot.toml` | `bot_token` |
| `sender/sender.toml` | `bot_token`, the same |
| `jobs/jobs.toml` | `backup_folder`, `backup_public_key` (step 5); `ping_vivo`, `ping_telegram`, `ping_copia` and `ping_api` to be told when something stops |

`jobs` will not start without the two backup values, so make the key pair of step 5 now.

To be told by mail when something stops, create these checks in [healthchecks.io](https://healthchecks.io), one for the
processes (`ping_vivo`), one for Telegram (`ping_telegram`), one for the backups (`ping_copia`) and, if you use the API, one for it (`ping_api`). Set each check's
Period to `health_every_minutes` and its Grace Time to 5 minutes.

### 4. Install

```sh
bash scripts/deploy.sh install
bash scripts/deploy.sh admin create-owner --telegram-id <your numeric Telegram id> --name "<your name>"
```

Then open the bot in Telegram, press Start and write, for example, «pagar la luz mañana». To see that the mail arrives,
run `bash scripts/deploy.sh stop jobs`, wait for the mail, and then `bash scripts/deploy.sh restart jobs`. A service you stop stays stopped, also
after a reboot, until you restart it.

After editing a file, `restart` the service that reads it. To move to new code: `git pull`, then
`bash scripts/deploy.sh update`. It backs up first, so it needs a linked backup account (step 5). If a migration fails,
the app stays stopped and the script says what to do. Each update leaves the old image on disk;
`docker image prune` removes it. Dependabot proposes new versions of the pinned images: merge, then update as above.

The script refuses to act on a project whose database uses another `BRAIN_HOME`. If you moved the folder, run
`docker compose -p brain --profile admin down` (no `-v`, so the data stays), then `bash scripts/deploy.sh update`,
which starts the app again (`install` if it was never installed). `update` needs a linked backup account (step 5): with
none yet, delete `installed` in the app's folder and run `install`.

Stopping `jobs` during a backup can leave the unencrypted dump in `~/brain/state/work/` until it starts again. If you
stop it for good, delete that directory.

### 5. Set up the backups

`jobs` dumps the database, encrypts it and copies it off the machine: daily at 03:00 in your time zone unless changed.
Without the steps below no backup is made and the `copia` check fails.

1. Make the key pair, best on another device: `age-keygen` with no options prints it and writes no file. Put the public
   key (`age1…`) in `backup_public_key`. Keep the private key (`AGE-SECRET-KEY-…`) in your password manager and on paper,
   never on this machine or in the repository: without it no backup can be read.
2. Set `backup_folder` in `jobs.toml` to where the copies go, as `<remote>:<folder>`, for example `drive:cerebro`. A
   plain path is refused. The remote is `backup_remote` in `bot.toml` (`drive` unless changed).
3. Make your own Google OAuth client, in the [Google Cloud console](https://console.cloud.google.com): in a project of
   yours, turn the **Google Drive API** on; set up the consent screen and publish the app **In production** (in testing,
   Google ends the sign-in after 7 days); create an OAuth client of type **TVs and Limited Input devices**. Put its two
   values in `google_client_id` and `google_client_secret` of `bot.toml`, and `restart bot`.
4. In Telegram, open `/ajustes`, «Copia de seguridad», «Cambiar cuenta», open the address it gives and type the code.
   Leave the Drive permission ticked. It then makes a first copy and tells you.
   To link without the chat instead, run `bash scripts/deploy.sh rclone config`, with the Desktop client and the scope
   of step 7. If you linked from the chat before, delete `~/brain/state/account.json` too, or the screen shows the old
   address.

5. To make a backup by hand and see how many bytes it copied:

   ```sh
   bash scripts/deploy.sh admin backup
   ```

### 6. Use the API

`api` answers programs of yours at `http://127.0.0.1:8765`, from this machine only. Each program sends a key, which can
read and change what you can in the bot:

```sh
bash scripts/deploy.sh admin create-api-key --name casa   # shown once; --private lets it see private items
read -rs KEY   # paste the key; it is not shown or kept in the history
printf 'header = "Authorization: Bearer %s"\n' "$KEY" | curl -s --config - http://127.0.0.1:8765/v1/today
unset KEY
```

To write, `POST` JSON with `Content-Type: application/json` and an `Idempotency-Key` header: any new value of 1 to 144
visible ASCII characters for each change. Send the same value and body again to retry, and nothing is done twice. This
captures a line as if you wrote it to the bot, then marks the item done:

```sh
read -rs KEY
brain() { printf 'header = "Authorization: Bearer %s"\n' "$KEY" | curl -s --config - "$@"; }
API=http://127.0.0.1:8765/v1
brain -H 'Content-Type: application/json' -H 'Idempotency-Key: arena-1' -d '{"text": "comprar arena mañana"}' $API/capture
ITEM=...      # the answer's item_id
brain $API/items/$ITEM      # read its version first: a change made since then is refused
brain -H 'Content-Type: application/json' -H 'Idempotency-Key: arena-hecho-1' -d '{"version": "..."}' $API/items/$ITEM/done
unset KEY; unset -f brain
```

A part that capture offers or applies is confirmed or removed with `POST $API/capture/parts/<part id>` and
`{"action": "confirm"}` or `{"action": "remove"}`. To swap the time of a captured item, `confirm` its `date` part with
`choice` as `HHMM` in your time zone, such as `"2000"`.

`PUT`, `PATCH` and `DELETE` take the same headers as `POST`. With the same `brain` and `API`, this creates an item,
renames it and records a payment of a debt. A change to an item sends the `version` of the last answer about it:

```sh
JSON='Content-Type: application/json'
brain -H "$JSON" -H 'Idempotency-Key: luz-1' -d '{"title": "pagar luz"}' $API/items
ITEM=...      # the answer's id
brain -X PATCH -H "$JSON" -H 'Idempotency-Key: luz-2' -d '{"title": "pagar la luz", "version": "..."}' $API/items/$ITEM
# A payment (`repayment`) needs a debt: first PUT $API/items/$ITEM/money with "direction": "owe", then POST a
# "principal" entry, the amount owed, to the address below.
brain -H "$JSON" -H 'Idempotency-Key: luz-5' -d '{"type": "repayment", "amount": "20", "version": "..."}' $API/items/$ITEM/entries
```

Settings, the week, days off and trips are read and changed the same way. With the same `brain`, `API` and `JSON`,
this changes a setting, replaces the work hours, then adds a day off and a trip. The week is written with the `version`
it was read with, and the blocks sent are all of that kind (weekdays are 1, Monday, to 7):

```sh
brain -X PUT -H "$JSON" -H 'Idempotency-Key: aviso-1' -d '{"value": 5}' $API/settings/snooze_limit
brain $API/week      # copy its version
brain -X PUT -H "$JSON" -H 'Idempotency-Key: horario-1' \
  -d '{"version": "...", "blocks": [{"weekdays": [1, 2, 3, 4, 5], "starts": "09:00", "ends": "18:00"}]}' $API/week/work
brain -H "$JSON" -H 'Idempotency-Key: libre-1' -d '{"kind": "off", "first_day": "2027-01-04"}' $API/days-off
brain -H "$JSON" -H 'Idempotency-Key: viaje-1' -d '{"first_day": "2027-02-01", "last_day": "2027-02-05"}' $API/trips
```

`list-api-keys` and `revoke-api-key --name casa` (also under `admin`) show and end them.

To reach it from your home network, write one address of this machine, and if you want a port, in
`~/brain/network.env`, then run `bash scripts/deploy.sh network` (a `restart` does not apply it):

```sh
BRAIN_API_ADDRESS=192.168.1.20
BRAIN_API_PORT=8765
```

**On the home network the key travels as plain HTTP, and `ufw` does not filter the ports that Docker publishes:** turn it
on only if you trust every device there. Only a private address is taken: `0.0.0.0` and public ones are refused. To go back, delete the file and run `network` again. If
the address is gone, only `api` stops working.

### 7. Restore

A restore needs the private key, in a file outside any repository and outside `~/brain` (`BRAIN_HOME`). Delete that
file afterwards.

Restoring runs what is in the backup as a superuser, and encryption does not prove who made it. If the machine or the
account may have been broken into, take a copy made before that, onto a new machine.

`bash scripts/restore_test.sh` does the three commands below for the newest backup, with your key typed hidden.

A **drill**, before real data goes in and after any change of key or folder. It restores into a separate, temporary
database, starts no process of the app and removes what it made:

```sh
bash scripts/deploy.sh rclone lsf drive:cerebro                        # your `backup_folder`
bash scripts/deploy.sh rclone copy drive:cerebro/<newest file> /download
bash scripts/deploy.sh drill ~/brain/download/<newest file> <key file>
```

To check beforehand that a Desktop client (below) sees the bot's copies, run
`bash scripts/desktop_client_check.sh`.

A real **recovery**, on a new machine. The old one must be off: two would use one bot token.

1. Prepare the machine (step 1), clone the repository, `init` and fill the files (step 3). Make no new key
   pair: put the same `backup_public_key` as before. With a new one, keep the old private key while old copies exist.
2. Give `rclone` your account. The bot's Google client (the TV kind) cannot sign in this way: make a second client of
   type **Desktop** in the **same** Google project.

   ```sh
   bash scripts/deploy.sh rclone config
   ```

   Name the remote as `backup_remote` (`drive`), choose Google Drive, give it the Desktop client's two values and the
   scope `drive.file`. Answer «no» to using a browser, and run the exact `rclone authorize` command it prints on a
   device that has one. An empty folder afterwards means the wrong client, not lost copies.
3. Fetch the newest copy and recover. The bot tells you which backup the data came from:

   ```sh
   bash scripts/deploy.sh rclone lsf drive:cerebro
   bash scripts/deploy.sh rclone copy drive:cerebro/<newest file> /download
   bash scripts/deploy.sh recover ~/brain/download/<newest file> <key file>
   ```

If it fails, the script says what to run next. It never deletes your data.

## For development

Without the script: [uv](https://docs.astral.sh/uv/), a PostgreSQL 17 server with an empty database and, for backups,
`pg_dump` and `pg_restore` 17 or later, [age](https://github.com/FiloSottile/age) and [rclone](https://rclone.org/).
Copy each `*.example.toml` without `.example` into a private directory outside any repository (`chmod 700`, files
`600`), fill it in, and export `BRAIN_CONFIG_DIR` (that directory) and `BRAIN_STATE_DIR` (a second private one, not synced anywhere). Then
`uv run python -m brain setup-database`, `migrate` and `create-owner`, and run each of these in its own terminal:

```sh
uv run --no-dev python -m brain ticker   # queues the reminders that are due
uv run --no-dev python -m brain sender   # sends them
uv run --no-dev python -m brain bot      # answers what you write and tap
uv run --no-dev python -m brain jobs     # backs up, and pings healthchecks.io
```

## Tests

Needs uv, Docker and the backup tools above. `scripts/pg.sh` starts a disposable PostgreSQL 17 and removes it
afterwards:

```sh
bash scripts/pg.sh uv run pytest -q
```

Formatting, lint and unused code, as CI checks them (no Docker needed):

```sh
bash scripts/check.sh
```

`deploy.sh` against a real Docker, offline and with its own project, as CI runs it:

```sh
bash scripts/smoke.sh
```

Test coverage, to look at; there is no minimum:

```sh
bash scripts/pg.sh uv run pytest -q --cov=brain --cov-report=term-missing
```

Known vulnerabilities in the locked dependencies, as the weekly `audit` workflow checks them:

```sh
file="$(mktemp)"
uv export --locked --no-hashes --all-groups --no-emit-project -q -o "$file"
uv run --locked pip-audit --disable-pip --no-deps -r "$file"
```

So that `git blame` skips the commits that only reformat, run once in a clone:

```sh
git config blame.ignoreRevsFile .git-blame-ignore-revs
```

## Documents

- `docs/spec-roadmap.md`: the modules and the release order.
- `docs/spec-<module>.md`: one spec per module.
- `docs/plan-r1.md`: the phases of release 1.
- `research/`: the research behind the decisions; where they differ, `docs/` wins.
