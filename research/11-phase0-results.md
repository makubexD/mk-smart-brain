# Deliverable 11 — Phase 0 results

Run on 2026-12-22 on the owner's Ubuntu PC, **not on the target server**. All data was invented. The code is in
`spikes/` and is to be thrown away.

## Outcome

- The core design holds: ledger, ticker and per-user isolation behaved as intended in PostgreSQL 17.
- **Language: Python.** The measured memory is far below the estimate.
- **One planned feature cannot work as described:** automatic debt reminders to contacts. A Telegram bot cannot message
  a contact who has not started it; on WhatsApp opt-in is required and a debt reminder is high risk (our inference). See
  spike 6. The owner has to decide what replaces it.

## Spikes

| # | Spike | Result |
|---|---|---|
| 1 | Ledger and balance | 19 tests pass, including 500 → 200 → 100 → reversal, overpayment, and two concurrent repayments under `read committed` |
| 2 | Ticker under forced kill | 7 tests, 3 runs, all pass. 500 policies, 20 external kills; in 18 to 20 of them the total was partial afterwards (a cumulative count, so not proof that each kill hit an open transaction), and only a few batches were done before the final clean run. Exactly 500 attempts and notifications. A kill between send and mark-sent sends that notification twice |
| 3 | Per-user isolation | 11 tests pass with forced row-level security and three non-superuser roles |
| 4–5 | Idle memory and language | Table below |
| 6 | Channel terms | A bot cannot message first; WhatsApp needs the recipient's opt-in and prohibits debt collection and peer-to-peer lending ([notebook 10](notebook/10-channel-terms.md)) |
| 7 | AI tool calling | 25 of 25 correct with `claude-sonnet-5-6` on the owner's plan. Layer accuracy and memory not measured ([notebook 11](notebook/11-ai-layer.md)) |

## Memory and image size

`docker stats` 60 seconds after 100 health requests. Disk usage is unpacked plus compressed layers.

| Container | Memory | Image, disk usage | Image, unpacked |
|---|---:|---:|---:|
| PostgreSQL 17 (empty database) | 28.93 MiB | 439 MB | 319 MB |
| Python 3.14 service (FastAPI, SQLAlchemy, psycopg, dateutil, dateparser, MCP SDK) | 90.11 MiB | 335 MB | 257 MB |
| Go service (pgx, rrule, MCP SDK) | 3.35 MiB | 17 MB | 13 MB |

The rule was fixed before measuring: Python stays unless Python plus PostgreSQL exceed the 1 GB estimate in
`08-recommendation.md`. Together they use about **119 MiB**, so Python stays. Go would save about 87 MiB. These are idle
figures with an empty database, not load figures.

## Findings Phase 1 and later must handle

1. **A retried repayment that settled a debt reports overpayment.** The validating trigger runs before the unique
   constraint on `(user_id, idempotency_key)`. Looking the key up before inserting is not enough: two concurrent requests
   both find nothing and the second still gets the overpayment error. The lookup has to happen after the commitment lock,
   or again when that error is returned, in a new transaction or after a savepoint.
2. **The application role can edit its own commitments directly.** The ledger triggers run as the caller, so `app` needs
   `UPDATE` on `commitment`, which also allows changing `status`, `currency` or `kind`. Candidate fixes, not tried: a
   column-level grant on `status` only, or triggers that run as the table owner. The second is safe only if the functions
   are owned by `owner` (not a superuser), set a fixed `search_path` with `pg_temp` last, and `TEMP` is revoked from
   `PUBLIC`: the audit showed a temporary table can shadow the balance view today.
3. **Delivery is at-least-once.** One duplicate per crash between send and record. Exactly-once would need the
   provider's help.
4. **Skipped occurrences are not counted yet.** The spike fires once for an overdue policy and records no count.
5. **A repayment names a person, the ledger needs a commitment.** The model looked it up first, so one tool-calling
   request is not enough as ADR-03 describes it.
6. **Reversing a mistaken principal marks the debt `settled`.** The plan's status rule gives this. A commitment with no
   live principal left should become `cancelled` instead.

## Not covered

- Measurement on the target server, and any load test.
- The ticker spike has no follow-up phases, recurrence rules, time zones, or a check that the commitment is still open.
- Ticker writes under row-level security: the `ticker` role was tested with no write access; Phase 1 grants writes on
  the follow-up tables only.
- Spanish input, ambiguous names, and any model other than the one above.
