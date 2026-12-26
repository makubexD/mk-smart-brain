# mk-smart-brain

A second brain used mainly from a phone: dates, bills, tasks and money owed either way. It keeps reminding until a
thing is done. The bot speaks Spanish. In progress: release 1.

## Running it

Needs [uv](https://docs.astral.sh/uv/) and a PostgreSQL 17 server with an empty database.

Backups also need these on `PATH`, on the machine that runs `jobs`:

- the PostgreSQL client tools (`pg_dump`, `pg_restore`), version 17 or later;
- [age](https://github.com/FiloSottile/age);
- [rclone](https://rclone.org/).

### 1. Create the bot

In Telegram, open `@BotFather`, send `/newbot`, choose a name and a username ending in `bot`, and keep the token it
gives. The token controls the bot: it goes only in the files below, never in the repository or a chat.

### 2. Write the configuration

Make a private directory outside any repository (`chmod 700`) and copy these files into it (`chmod 600`):

| Copy | As | Fill in |
|---|---|---|
| `config.example.toml` | `config.toml` | the five database addresses; used by the setup commands |
| `ticker.example.toml` | `ticker.toml` | `ticker_dsn` |
| `sender.example.toml` | `sender.toml` | `ticker_dsn`, `app_dsn`, `bot_token` |
| `bot.example.toml` | `bot.toml` | `app_dsn`, `bot_token` |
| `jobs.example.toml` | `jobs.toml` | `backup_dsn`, `backup_folder`, `backup_public_key`; `ping_vivo`, `ping_telegram` and `ping_copia` to be told when something stops |

Make a second directory, also outside any repository (`chmod 700`), where `ticker`, `sender`, `bot` and `jobs` share how
they are doing. It holds codes and instants, and for backups the account's token and email, the encrypted copies and, during a run, the unencrypted
dump: keep it private and do not sync it. None of them starts if others can write to it.

```sh
export BRAIN_CONFIG_DIR=<that directory>
export BRAIN_STATE_DIR=<the second directory>
```

### 3. Prepare the database, once

```sh
uv run python -m brain setup-database
uv run python -m brain migrate
uv run python -m brain create-owner --telegram-id <your numeric Telegram id> --name "<your name>"
```

The id is a number, not the `@username`. Anyone can write to a bot, so to find yours send it a word of your own,
run this before starting the bot, and take `message.from.id` of the message whose `text` is that word:

```sh
read -rs TOKEN   # paste the token; it is not shown or kept in the history
# The address goes on standard input, so the token is not in the process list.
printf 'url = "https://api.telegram.org/bot%s/getUpdates"\n' "$TOKEN" | curl -s --config -
unset TOKEN
```

### 4. Run the four commands

Each runs until stopped, in its own terminal with `BRAIN_CONFIG_DIR` and `BRAIN_STATE_DIR` set:

```sh
uv run --no-dev python -m brain ticker   # queues the reminders that are due
uv run --no-dev python -m brain sender   # sends them
uv run --no-dev python -m brain bot      # answers what you write and tap
uv run --no-dev python -m brain jobs     # backs up, and pings healthchecks.io
```

Stopping `jobs` during a backup can leave the unencrypted dump in `work/` in the state directory until it starts again.
If you stop it for good, delete that directory.

To be told by mail when something stops, create three checks in [healthchecks.io](https://healthchecks.io), one for the
processes (`ping_vivo`), one for Telegram (`ping_telegram`) and one for the backups (`ping_copia`). Set each check's
Period to `health_every_minutes` and its Grace Time to 5 minutes. Then stop `jobs` once and see that the mail arrives.

Then open the bot in Telegram, press Start and write, for example, «pagar la luz mañana».

### 5. Set up the backups

`jobs` dumps the database, encrypts it and copies it off the machine: daily at 03:00 in your time zone unless changed.
Without the steps below no backup is made and the `copia` check fails.

1. Make the key pair, best on another device: `age-keygen` with no options prints it and writes no file. Put the public
   key (`age1…`) in `backup_public_key`. Keep the private key (`AGE-SECRET-KEY-…`) in your password manager and on paper,
   never on this machine or in the repository: without it no backup can be read.
2. Set `backup_folder` in `jobs.toml` to where the copies go, as `<remote>:<folder>`, for example `drive:cerebro`. A
   plain path is refused. The remote is `backup_remote` in `bot.toml` (`drive` unless changed); if you already linked by
   hand under another name, set `backup_remote` to it first.
3. Make your own Google OAuth client, in the [Google Cloud console](https://console.cloud.google.com): in a project of
   yours, turn the **Google Drive API** on; set up the consent screen and publish the app **In production** (in testing,
   Google ends the sign-in after 7 days); create an OAuth client of type **TVs and Limited Input devices**. Put its two
   values in `google_client_id` and `google_client_secret` of `bot.toml`, and restart `bot`.
4. In Telegram, open `/ajustes`, «Copia de seguridad», «Cambiar cuenta», open the address it gives and type the code.
   Leave the Drive permission ticked. It then makes a first copy and tells you; `jobs` must be running.

   To link without the chat instead, run `rclone` with the `drive.file` scope, into the state directory (the default path
   of `rclone` would leave it unlinked). If you linked from the chat before, delete `account.json` there too, or the
   screen shows the old address:

   ```sh
   rclone config --config "$BRAIN_STATE_DIR/rclone.conf"
   ```

5. To make a backup by hand and see how many bytes it copied:

   ```sh
   uv run python -m brain backup
   ```

### 6. Restore

A restore needs the private key and an empty PostgreSQL 17: one with no database of the name in your DSNs. Set
`config.toml` to that server, copy the newest `brain-….dump.age` from your folder (`rclone copy`), and put the key in a
file outside any repository. The server must have no superuser and no login role but yours and the app's.

Restoring runs what is in the file as a superuser, and encryption does not prove who made it. If the machine or the
account may have been broken into, take a copy made before that, onto a new server.

A **drill**, before real data goes in and after any change of key or folder. Use a separate server, never the live one,
and run no process against it: a second bot would take the live one's messages.

```sh
uv run python -m brain restore <copy> --identity <key file> --drill
```

A real **recovery**, with `BRAIN_STATE_DIR` set. Start the processes afterwards; the bot tells you which backup the data
came from:

```sh
uv run python -m brain restore <copy> --identity <key file> --recovery
```

Delete the key file after either one. A stopped command removes its unencrypted file, but a power cut or `kill -9` can
leave it in the temporary directory (`/tmp/tmp*/brain.dump`): delete it. If it fails after the data started going in, drop the database before trying
again; the command drops nothing.

## Tests

Needs uv, Docker and the three backup tools above. `scripts/pg.sh` starts a disposable PostgreSQL 17 and removes it
afterwards:

```sh
bash scripts/pg.sh uv run pytest -q
```

Formatting, lint and unused code, as CI checks them (no Docker needed):

```sh
bash scripts/check.sh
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
