# mk-smart-brain

A second brain used mainly from a phone: dates, bills, tasks and money owed either way. It keeps reminding until a
thing is done. The bot speaks Spanish. In progress: release 1, phase 1 (accounts and data isolation).

## The ticker

Queues the reminders that are due, every 30 seconds. Nothing sends them yet. Copy `ticker.example.toml` as
`ticker.toml` into the private configuration directory, then:

```sh
BRAIN_CONFIG_DIR=<that directory> uv run python -m brain ticker
```

## The sender

Sends what the ticker queued, and edits the messages it has to. It has no chat to send to yet: the command comes in
phase 8, with Telegram. Then copy `sender.example.toml` as `sender.toml` into the private configuration directory and
run:

```sh
BRAIN_CONFIG_DIR=<that directory> uv run python -m brain sender
```

## Tests

Needs [uv](https://docs.astral.sh/uv/) and Docker. `scripts/pg.sh` starts a disposable PostgreSQL 17 and removes it
afterwards:

```sh
bash scripts/pg.sh uv run pytest -q
```

## Documents

- `docs/spec-roadmap.md`: the modules and the release order.
- `docs/spec-<module>.md`: one spec per module.
- `docs/plan-r1.md`: the phases of release 1.
- `research/`: the research behind the decisions; where they differ, `docs/` wins.
