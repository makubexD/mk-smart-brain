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
| `jobs.example.toml` | `jobs.toml` | `backup_dsn`; `ping_vivo` and `ping_telegram` to be told when something stops |

Make a second directory, also outside any repository (`chmod 700`), where `ticker`, `sender`, `bot` and `jobs` share how
they are doing. It holds codes and instants only; none of them starts if others can write to it.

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
uv run python -m brain ticker   # queues the reminders that are due
uv run python -m brain sender   # sends them
uv run python -m brain bot      # answers what you write and tap
uv run python -m brain jobs     # pings healthchecks.io about the other three
```

To be told by mail when something stops, create two checks in [healthchecks.io](https://healthchecks.io), one for the
processes (`ping_vivo`) and one for Telegram (`ping_telegram`). Set each check's Period to `health_every_minutes` and
its Grace Time to 5 minutes. Then stop `jobs` once and see that the mail arrives.

Then open the bot in Telegram, press Start and write, for example, «pagar la luz mañana».

## Tests

Needs uv, Docker and the three backup tools above. `scripts/pg.sh` starts a disposable PostgreSQL 17 and removes it
afterwards:

```sh
bash scripts/pg.sh uv run pytest -q
```

## Documents

- `docs/spec-roadmap.md`: the modules and the release order.
- `docs/spec-<module>.md`: one spec per module.
- `docs/plan-r1.md`: the phases of release 1.
- `research/`: the research behind the decisions; where they differ, `docs/` wins.
