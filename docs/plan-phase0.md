# Plan: Phase 0 spikes

Source: `research/09-roadmap.md` (Phase 0) and `research/HANDOFF.md`. All code under `spikes/` is thrown away after
Phase 0. Each spike is time-boxed to one implementation attempt plus one retry; a spike that does not fit is reported, not grown.

## Owner decisions (2026-12-22)

- **Public, multi-user.** Anyone can use the application, and each user's data is stored separately. This replaces
  the single-user assumption in `05-domain-model.md`.
- **Telegram and WhatsApp**, both. Reminders and follow-ups may go to the user's contacts (for example, asking for
  money owed) when the user configures it.
- **AI comparison spike uses Claude.** This is for the research only. Which AI the application uses stays open
  (ADR-03: optional and swappable).
- Still open: Python or Go (step 5 measures it).

## Rules for every step

- Claude models only (owner, 2026-12-22): nothing goes to the DeepSeek worker (`mk-exec`). Commit trailer:
  `Route: inline:worker unavailable`.
- Python runs with `uv run --with pytest --with 'psycopg[binary]'`; do not install anything on the host.
- PostgreSQL is a disposable `postgres:17-alpine` container started by `spikes/pg.sh`, bound to `127.0.0.1` on a
  random port, and removed on exit. Never stop or remove a container the script did not start.
- Data is invented. No secrets or personal data in any file.

## Step 1: Ledger and balance spike `[inline: owner wants Claude models only]`

Files: `spikes/pg.sh`, `spikes/ledger/schema.sql`, `spikes/ledger/test_ledger.py`.

`spikes/pg.sh <command...>`: start the container; wait, with a timeout, until
`docker exec <id> pg_isready -q -h 127.0.0.1 -U postgres` succeeds (the Docker port proxy accepts connections before
PostgreSQL does); export `SPIKE_DSN` as a `postgresql://` URL; run the command; remove the container by its own id in an
`EXIT INT TERM` trap; exit with the command's status.

Schema: `commitment` (id uuid, user_id uuid, kind, currency char(3), status `open|settled|written_off`) and
`ledger_entry` (id uuid, user_id, commitment_id, entry_type, amount numeric(18,4) > 0, currency, reverses_entry_id,
idempotency_key, unique on (user_id, idempotency_key)). Entry types, their signs and the `commitment_balance` view are
those of `research/05-domain-model.md` section 4. Triggers on `ledger_entry`: lock the commitment row
(`FOR UPDATE`) and validate in a `BEFORE INSERT` trigger; set the status in an `AFTER INSERT` trigger: balance 0 and the entry is `write_off` gives
`written_off`; balance 0 otherwise gives `settled`; balance above 0 gives `open`.

The `BEFORE` trigger computes the current balance plus the new entry's effect and rejects, each with its own SQLSTATE:

- `reverses_entry_id` set on anything but a `reversal`, or missing on a `reversal`;
- a reversal whose amount differs from the original's;
- any entry that would leave the balance below 0 (`write_off`, `adjustment_down` and reversing a principal included);
- any entry on a commitment whose kind is not `payable` or `receivable`;
- a transaction whose `current_setting('transaction_isolation')` is not `read committed` (the lock does not protect at
  higher levels).

Reversing a `write_off` gives `open`.

Test cases:

1. principal 500, repayment 200, repayment 100: outstanding 200, status `open`.
2. Reverse the 100: outstanding 300.
3. Then repayment 300: outstanding 0, status `settled`.
4. Reverse that 300: outstanding 300, status `open`.
5. Repayment above the outstanding amount: rejected, balance unchanged.
6. `UPDATE` or `DELETE` on `ledger_entry`: raises.
7. Same `idempotency_key` twice for one user: unique violation. Same key for another user: accepted.
8. Reversing an already reversed entry, or reversing a reversal: rejected.
9. `reverses_entry_id` from another commitment: rejected.
10. Entry currency different from the commitment's: rejected.
11. `write_off` of the whole remainder: outstanding 0, status `written_off`.
12. Principal 500. T1 inserts a repayment of 300 and stays open; T2 inserts 300 in a thread. `pg_stat_activity` shows T2
    with `wait_event_type = 'Lock'`; then T1 commits. T2 fails with the overpayment SQLSTATE (not `40P01`), outstanding
    200.
13. A repayment in a `repeatable read` transaction: rejected.
14. One test for each other rule of the `BEFORE` trigger list: rejected, balance unchanged.
15. Reverse a `write_off`: status `open`.

Test: `bash spikes/pg.sh uv run --with pytest --with 'psycopg[binary]' pytest -q spikes/ledger`

## Step 2: Follow-up ticker under forced kill `[inline: owner wants Claude models only]`

Files: `spikes/ticker/schema.sql`, `spikes/ticker/ticker.py`, `spikes/ticker/test_ticker.py`.

Schema: `follow_up_policy` (id, user_id, status, next_fire_at, interval_seconds, attempt_count, revision),
`follow_up_attempt` (id, policy_id, scheduled_for, fired_at, unique (policy_id, scheduled_for)), `notification` (id,
attempt_id unique, status `pending|sent`).

`ticker.py`: `tick` takes due `active` policies in batches with `FOR UPDATE SKIP LOCKED`; in one transaction per batch
it inserts the attempt (`ON CONFLICT DO NOTHING`), inserts a notification only if the attempt was inserted, and moves
`next_fire_at` to the first `scheduled_for + n * interval_seconds` after now. `deliver` sends `pending` notifications
by appending the notification id to a file (the fake provider), flushes it, then marks them `sent`. An environment variable
`CRASH_POINT` makes the process `SIGKILL` itself at a named point; `BATCH_DELAY_MS` sleeps inside each batch
transaction between the attempt insert and the commit. `tick` also increments `attempt_count` and `revision`.

Tests start the ticker with `[sys.executable, 'ticker.py', ...]` (never through `uv run`, which would take the kill
instead of the child) and assert `returncode == -9` after each kill. The ticker sets `application_name='ticker'`; before
each rerun the test waits until `pg_stat_activity` shows no such backend (a killed process's session can still hold row
locks, which `SKIP LOCKED` would pass over). Seed `interval_seconds` of at least 86400 unless the case says otherwise.

Test cases:

1. 100 due policies, one run: 100 attempts, 100 notifications, every `next_fire_at` in the future.
2. A second run right after: nothing new.
3. Kill after the attempt inserts, before commit: 0 attempts and 0 notifications; rerun gives exactly 100 of each.
4. Batch size 10, kill after the first commit: 10 attempts; rerun gives 100 in total, none duplicated.
5. Two ticker processes, batch size 10, one held inside its transaction by `BATCH_DELAY_MS`: the other completes
   other policies meanwhile, both process more than 0, exactly 100 attempts, every `attempt_count` is 1.
6. A policy 5 intervals overdue: exactly 1 attempt, `next_fire_at` in the future on the same interval grid.
7. 500 due policies, batch size 10, `BATCH_DELAY_MS=50`, `kill -9` from outside at random moments 20 times, then one
   clean run: exactly 500 attempts and 500 notifications. At least 5 kills must leave an attempt count strictly between
   0 and 500, or the test fails as inconclusive.
8. Kill in `deliver` after the provider write, before marking `sent`; rerun: the id appears twice in the file. This
   records that delivery is at-least-once, which Phase 6 has to handle.

Test: `bash spikes/pg.sh uv run --with pytest --with 'psycopg[binary]' pytest -q spikes/ticker`

## Step 3: Per-user data isolation `[inline: owner wants Claude models only]`

Files: `spikes/tenancy/schema.sql`, `spikes/tenancy/test_tenancy.py`. Read-only input: `spikes/ledger/schema.sql`,
loaded first; the tenancy schema applies its changes on top (tables, triggers and view come from there).

`commitment` and `ledger_entry` carry `user_id`. `ledger_entry` references `commitment` by the composite key
(user_id, commitment_id). Row-level security is enabled and forced, with `USING` and
`WITH CHECK` on `user_id = NULLIF(current_setting('app.user_id', true), '')::uuid`; tests set it with
`set_config('app.user_id', %s, true)`. Three `LOGIN` roles, none superuser, each used through its own real connection
(never `SET ROLE` from the superuser): `owner` (owns tables and view, no bypass), `app` (no bypass; select, insert and
update as the triggers need) and `ticker` (`BYPASSRLS`, no write access on `commitment` or
`ledger_entry`; Phase 1 grants it writes on the follow-up tables only). The balance view uses `security_invoker = true`.

Test cases, as role `app` unless stated:

1. User A sees only A's commitments, ledger entries and balances.
2. User B updating A's commitment by id: 0 rows affected.
3. User B inserting a row with `user_id` = A: rejected.
4. User B inserting a ledger entry, `user_id` = B, on A's commitment: rejected (by the trigger or the foreign key).
5. No `app.user_id` set: 0 rows, no error.
6. After a transaction that set `app.user_id` ends, the same connection sees 0 rows.
7. Role `ticker` sees rows of both users; inserting into `commitment` or `ledger_entry` is rejected.
8. Role `owner` with no `app.user_id` sees 0 rows.
9. User A updating its own commitment to `user_id` = B: rejected.
10. As `app`, a valid repayment of the full balance succeeds and the status becomes `settled`.

Test: `bash spikes/pg.sh uv run --with pytest --with 'psycopg[binary]' pytest -q spikes/tenancy`

## Step 4: Minimal Python service for the memory measurement `[inline: owner wants Claude models only]`

Files: `spikes/idle/python/app.py`, `spikes/idle/python/requirements.txt`, `spikes/idle/python/Dockerfile`.

FastAPI, SQLAlchemy 2 and one uvicorn worker on `python:3.14-slim`, with `psycopg[binary]` and pinned versions. The
app also imports the rest of the recommended stack (`python-dateutil`, `dateparser`, the MCP SDK), since idle memory
is mostly imports. `DATABASE_URL` is `postgresql://`; `app.py` rewrites it to `postgresql+psycopg://`. `GET /health` runs `SELECT 1`
against `DATABASE_URL` and returns `{"ok": true}`. Port 8000.

Test: build the image, then under `bash spikes/pg.sh` run it with `--network host` and
`DATABASE_URL=$SPIKE_DSN`, curl `/health` until it returns 200, and remove that container.

## Step 5: Minimal Go service and the measurement `[inline: owner wants Claude models only]`

Files: `spikes/idle/go/main.go`, `spikes/idle/go/go.mod`, `spikes/idle/go/Dockerfile`, `spikes/idle/measure.sh`.

The same `/health` with `net/http` and `pgxpool`, linking the nearest Go equivalents (an rrule library and the Go MCP
SDK), built in a multi-stage Dockerfile (Go is not installed on the host;
the build may run `go mod tidy`). `measure.sh` builds both images, starts one `postgres:17-alpine` and both services
on a network it creates, sends 100 requests to each, waits 60 s, then prints memory from `docker stats --no-stream`
and image size for the three containers. Both services get the same `postgresql://` `DATABASE_URL`. It fails if any health check fails, and removes only what it created.

**Decision rule, fixed before measuring:** Python stays unless the Python backend plus PostgreSQL use more than the
1 GB estimate in `research/08-recommendation.md`. The roadmap's "top two task candidates" are not re-measured: ADR-05
rejects an external task backend and research already measured them (Vikunja about 111 MB, tududi about 150 MB).

Test: `bash spikes/idle/measure.sh`

## Step 6: WhatsApp and Telegram terms `[inline: web research]`

File: `research/notebook/10-channel-terms.md`.

From Meta's and Telegram's own pages, with URL and date per claim: whether a user's reminder to a third party (debt
collection included) is allowed; opt-in, templates, the reply window, pricing; business verification and whether one
platform number can send for many users; the reported ban since 2026-01-15 on general-purpose AI assistants on the
Business API (ADR-11, notebook 09); App Review for apps serving other businesses; whether a debt reminder would be
categorised as marketing, and any announced end of marketing messages on Cloud API; whether a Telegram bot can message a person who never started it. A page that
cannot be fetched is listed as unconfirmed.

If the terms forbid a platform number or bot messaging contacts who never opted in, say so plainly at the top and flag
it for the owner; do not design around the terms. Also evaluate the user-sent fallback (a prefilled `wa.me` or
Telegram share link that the user taps to send) and report it as an option, not a decision.

Test: every claim in the file has a source URL or is marked unconfirmed.

## Step 7: AI layer comparison `[inline: measures model behavior]`

Files: `spikes/ai/`, `research/notebook/11-ai-layer.md`.

Five tool calls on invented data against a fake backend: record a debt, record a repayment, ask a balance, store a
fact without creating a reminder, request a message to a contact (must end as an approval, never a send). Compare our
thin module, OpenJarvis as an MCP client and one other light MCP-capable agent, all on Claude: correct calls out of
five, memory, setup effort.
Write each task's expected tool and arguments before running, and run each task 5 times per layer. OpenJarvis runs in a
container (it needs a Rust build). The third agent is chosen at run time and named in the notebook with the reason.

**Needs an Anthropic API key** from the Console organization linked to the owner's plan, so the plan's monthly API
credits pay for it. The key lives in `~/.config/mk-smart-brain/env` (mode 600, outside the repo) and is loaded only into
the spike's own processes: exported in the shell, it would make Claude Code bill the API instead of the plan. Never
print it. Without the file, skip this step, record it as not run and go on. Never set `ANTHROPIC_BASE_URL`.

Test: the notebook has one result row per layer and task, or says why the step was not run.

## Step 8: Results and ADRs `[inline: judgment]`

Files: `research/11-phase0-results.md`, `research/10-adrs.md`, `research/05-domain-model.md`, `research/08-recommendation.md`, `research/09-roadmap.md`, `research/HANDOFF.md`,
`research/README.md`.

A written result per spike with measured numbers and the language choice. ADR-01 to ADR-12 move to accepted or
revised (ADR-03 stays proposed if step 7 did not run). New ADRs for per-user isolation and for the channels, including
consent for messages to contacts. Every `## ADR-` heading
gets its own `**Status.**` line. ADR-06 records the `read committed` requirement; ADR-07 confirms no queue library at
first and says where skipped-occurrence counting lands (Phase 5). The domain model gains `user` and `user_id`, and its
state diagram lets a reversed `write_off` reopen. Phase 6's criterion "no notification sent twice" is rewritten to what
step 2 case 8 shows: at most one duplicate per crash, detectable from rows. Measuring on the target server is listed as
still open. The recommendation and roadmap follow the public multi-user decision
(Phase 1 needs user accounts and linking a Telegram or WhatsApp identity to a user, not only an API key). The handoff's
open decisions are brought up to date. Memory numbers are from the owner's PC,
not the target server, and the file says so.

Test: `grep -c '^## ADR-' research/10-adrs.md` equals `grep -c '^\*\*Status' research/10-adrs.md`, and no status says
proposed except as noted above.
