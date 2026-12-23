# Deliverable 9 — Implementation roadmap

This roadmap follows the recommended architecture in `08-recommendation.md`: an owned modular monolith on PostgreSQL, with AI and third-party apps attached as optional adapters.

The phase numbering follows the brief. Phase 7 is renamed, because the investigation does not support committing to OpenJarvis yet (see ADR-03).

Each phase ends with the acceptance scenarios it must pass. Scenario letters refer to section 6 of the brief.

## Dependency overview

```mermaid
flowchart LR
    P0[0 Validation] --> P1[1 Domain and storage]
    P1 --> P2[2 People, memory, search]
    P1 --> P3[3 Commitments]
    P3 --> P4[4 Ledger]
    P3 --> P5[5 Follow-up engine]
    P4 --> P5
    P5 --> P6[6 Notifications and integrations]
    P6 --> P8[8 Telegram and PWA]
    P2 --> P7[7 AI orchestration]
    P6 --> P7
    P8 --> P9[9 WhatsApp and external automation]
    P7 --> P9
    P6 --> P10[10 Hardening]
```

Phase 8 can start before Phase 7. A Telegram bot with fixed commands and a PWA do not need an LLM.

## Phase 0 — Research and technical validation

**Done** (2026-12-22). Results: `11-phase0-results.md`. Exceptions: nothing was measured on the target server; the task candidates were not re-measured (ADR-05 rejects an external task backend); the AI layers were compared from docs only, so ADR-03 stays proposed.

| | |
|---|---|
| **Objectives** | Close the open questions this investigation could not settle by reading code. |
| **Features** | None. Spikes only, thrown away afterwards. |
| **Work** | 1. Run the top two task candidates in Docker on the target server and measure idle memory. 2. Spike the follow-up ticker against PostgreSQL: kill the process mid-fire and confirm no duplicate and no lost attempt. 3. Spike the ledger view with the S/500 example and a reversal. 4. Compare two or three AI layers against the same five tool calls (see ADR-03). 5. Confirm WhatsApp Cloud API terms from Meta's own pages, which were unreachable from the research environment. 6. Decide single-user versus multi-user. |
| **Dependencies** | A Linux host with Docker. |
| **Acceptance criteria** | A written result for each spike; the Python-versus-Go decision confirmed with measured numbers. |
| **Technical decisions** | Language, queue library, single-user or not. |
| **Risks** | Spikes grow into the product. Time-box them. |
| **Definition of Done** | ADRs 01 to 12 moved from "proposed" to "accepted" or revised. |

## Phase 1 — Domain model and permanent data storage

| | |
|---|---|
| **Objectives** | A running service with the schema, migrations and audit trail. |
| **Features** | PostgreSQL schema from `05-domain-model.md`; migrations; `event` log; API skeleton with OpenAPI; user accounts; per-user row-level security and database roles (ADR-13); API keys scoped to a user; linking a Telegram or WhatsApp identity to a user; health check; Docker Compose with a persistent volume. |
| **Dependencies** | Phase 0. |
| **Acceptance criteria** | `docker compose up` on a clean host gives a healthy API; migrations run forward and back; every write produces an event; one user cannot read or change another's records; a retried write with the same idempotency key returns the first result; `app` cannot set a commitment's status, currency or kind by hand. |
| **Technical decisions** | Migration tool; UUID versus integer keys; idempotency-key handling at the API edge. |
| **Risks** | Over-modelling before real use. Keep `structured` JSONB fields as the escape hatch. |
| **Definition of Done** | CI runs migrations and API tests against a real PostgreSQL. |

## Phase 2 — People, memory and search

| | |
|---|---|
| **Objectives** | Capture and retrieve permanent information. |
| **Features** | CRUD for people, relationships and aliases; memory with revisions; tags and categories; attachments; full-text search with Spanish configuration; fuzzy person matching. |
| **Dependencies** | Phase 1. |
| **Acceptance criteria** | Scenarios **F** and **G** pass through the REST API: the Honda HR-V fact is stored, updated with history, and retrieved with its record ID; no reminder is created. |
| **Technical decisions** | Search configuration; attachment storage (local volume first). |
| **Risks** | Search quality on short Spanish notes. Measure with a small fixed query set. |
| **Definition of Done** | Search tests with fixed expected results; export of all memories to JSON. |

## Phase 3 — Tasks and obligations

| | |
|---|---|
| **Objectives** | Commitments with states and completion conditions. |
| **Features** | `commitment` CRUD for all kinds; draft records with `missing_fields`; state machine with events; due-date precision including month-end; listing and grouping by person and due date. |
| **Dependencies** | Phase 1; Phase 2 for people. |
| **Acceptance criteria** | Scenario **B** passes (amount added later). Scenario **L** passes at API level: a commitment with missing essentials is stored as `draft` and reports what is missing. |
| **Technical decisions** | Whether recurring chores are in scope (domain-model open question). |
| **Risks** | Scope creep into a full task manager. |
| **Definition of Done** | Every transition covered by a test that also asserts the event row. |

## Phase 4 — Financial ledger and partial payments

| | |
|---|---|
| **Objectives** | Money that is always correct. |
| **Features** | Append-only `ledger_entry`; balance view; automatic settlement at zero; reversals; evidence attachments; per-currency summaries. |
| **Dependencies** | Phase 3. |
| **Acceptance criteria** | Scenario **C** ledger part passes: 500, then 200, then 100 gives 200 outstanding and status `open`; a final 200 settles it. Scenario **H** passes: owed, owing and waiting-for lists exclude settled records and group by person. |
| **Technical decisions** | Overpayment handling; rounding rules. |
| **Risks** | A bug here damages trust in the whole product. Use property-based tests on the balance. |
| **Definition of Done** | Database trigger blocks update and delete on ledger rows; replaying the same idempotency key creates no second entry. |

## Phase 5 — Follow-up engine and scheduler

| | |
|---|---|
| **Objectives** | Deterministic, restart-safe follow-ups. |
| **Features** | `follow_up_policy` with phases; ticker with `SKIP LOCKED`; attempts with unique keys; snooze and pause; escalation; misfire coalescing with a count of skipped occurrences; "why did this fire" endpoint. |
| **Dependencies** | Phases 3 and 4. |
| **Acceptance criteria** | Scenarios **A**, **I**, **J** and **K** pass with a fake notification channel. The restart test kills the process during a fire and asserts exactly one attempt. |
| **Technical decisions** | Ticker interval; queue library for delivery only. |
| **Risks** | Time-zone and daylight-saving edge cases; clock jumps. Test with a controllable clock. |
| **Definition of Done** | A simulated 90-day run of the brief's policies produces the expected attempt list exactly. |

## Phase 6 — Notification and integration infrastructure

| | |
|---|---|
| **Objectives** | Reliable delivery through pluggable channels. |
| **Features** | Outbox and delivery worker with retry and backoff; channel adapter interface; email and generic webhook channels; signed outbound webhooks; inbound webhook endpoint with signature validation; delivery status tracking. |
| **Dependencies** | Phase 5. |
| **Acceptance criteria** | A failed channel is retried, then reported to the owner on another channel; a crash between send and record repeats at most one send per crash, and a send state committed before the provider call makes the possible repeat detectable from rows (the spike does not have it). |
| **Technical decisions** | At-least-once delivery with provider-side dedup where available. |
| **Risks** | Exactly-once delivery is not achievable; document the chosen trade-off. |
| **Definition of Done** | Adapter contract tests; a second adapter written without touching the core. |

## Phase 7 — AI orchestration (optional layer)

| | |
|---|---|
| **Objectives** | Natural-language capture and retrieval without giving the model authority. |
| **Features** | An MCP server exposing backend operations as tools; a thin intent-parsing service; the approval flow for risky actions; clarification prompts when essentials are missing; deterministic date parsing before the model is consulted. |
| **Dependencies** | Phases 2 and 6. |
| **Acceptance criteria** | Scenario **L** passes conversationally. A prompt-injection test set cannot record a repayment or cancel a commitment without owner approval. With the model unreachable, scenario **J** still passes. |
| **Technical decisions** | Which AI layer to use (ADR-03). The backend exposes MCP tools either way, so the choice is reversible. |
| **Risks** | The model inventing people, dates or amounts. Mitigation: the backend rejects unknown people and requires confirmation for new ones. |
| **Definition of Done** | Evaluation set of at least 50 Spanish and English utterances with expected tool calls. |

## Phase 8 — Telegram and PWA interfaces

| | |
|---|---|
| **Objectives** | Daily usable interfaces. |
| **Features** | Telegram bot using long polling (no inbound port needed): capture, list, mark paid, record repayment, snooze buttons. PWA: lists, detail with ledger and history, search, capture form, web push. |
| **Dependencies** | Phase 6; Phase 7 for free-text capture. |
| **Acceptance criteria** | Scenarios **A**, **C**, **F**, **G**, **H** and **K** pass end to end from Telegram. |
| **Technical decisions** | PWA framework; whether the PWA is served by the backend container. |
| **Risks** | Telegram bots cannot start a chat; each user must message the bot first. |
| **Definition of Done** | Both interfaces use only the public REST API. |

## Phase 9 — WhatsApp and external automation

| | |
|---|---|
| **Objectives** | Official WhatsApp channel, within Meta's rules. |
| **Features** | Cloud API adapter; webhook signature validation; template management; per-recipient opt-in records; rate limiting; owner-directed reminders first, messages to contacts only under ADR-14 (the contact's opt-in and the user's approval, no debt reminders); optional n8n hook for other integrations. |
| **Dependencies** | Phases 7 and 8; a public HTTPS endpoint. |
| **Acceptance criteria** | Scenario **D** passes. Scenario **E** passes in its permitted form: the system checks opt-in and template availability, asks for authorisation, records delivery results, deduplicates and stops on invoice receipt. |
| **Technical decisions** | Whether third-party sending is offered at all, or replaced by a reminder to the owner with a pre-filled `wa.me` link. |
| **Risks** | Policy and pricing (see `notebook/09`). Repeated daily messages to a third party risk blocks and a quality downgrade. Terms read in Phase 0 (`notebook/10`). |
| **Definition of Done** | No unofficial WhatsApp library anywhere in the dependency tree. |

## Phase 10 — Security, observability, backups and production hardening

| | |
|---|---|
| **Objectives** | Safe to run unattended on a home server. |
| **Features** | Scheduled `pg_dump` plus attachment backup with restore test; structured logs; metrics endpoint; token rotation; rate limiting; secrets from environment or files; upgrade and rollback procedure; full data export. |
| **Dependencies** | Phase 6 onward; much of this should start earlier and finish here. |
| **Acceptance criteria** | A restore onto a clean host reproduces balances and pending schedules exactly; an expired or revoked token is rejected. |
| **Technical decisions** | Encryption at rest (disk-level or application-level for sensitive fields). |
| **Risks** | Untested backups. The restore test must run on a schedule. |
| **Definition of Done** | A written runbook; an alert when the ticker has not run for five minutes. |

## Smallest useful release

Phases 1, 3, 4, 5, 6 and the Telegram half of Phase 8 give a working "remind me until it is actually done" system with correct partial repayments and no AI. That subset covers scenarios A, B, C, H, I, J and K.
