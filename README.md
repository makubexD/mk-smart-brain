# mk-smart-brain

A second brain used mainly from a phone: dates, bills, tasks and money owed either way. It keeps reminding until a
thing is done. The bot speaks Spanish. In progress: release 1, phase 1 (accounts and data isolation).

## The ticker

Queues the reminders that are due, every 30 seconds. Nothing sends them yet. Copy `ticker.example.toml` as
`ticker.toml` into the private configuration directory, then:

```sh
BRAIN_CONFIG_DIR=<that directory> uv run python -m brain ticker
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
