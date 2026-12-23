# Notebook 02 — Nod (n8n-io/nod) and n8n (n8n-io/n8n)

**Method.** Static analysis of the local clones only. Nothing was built, started or executed (no Docker daemon, no database), so **no capability in this notebook is classified "Implemented and verified"**. The best available grade is "Implemented but not tested (code read)". READMEs and docs were used only where flagged as "Documented but not verified".

| Repo | Commit inspected | Version in `package.json` | History |
|---|---|---|---|
| nod | `c4cbf5e1` (2026-12-22) | `0.1.0` (`package.json:3`) | 2,258 commits, first commit 2026-09-24, 74 author identities in `git shortlog` |
| n8n | `e01626969a` (2026-12-22) | monorepo `3.7.0` (`package.json:3`) | 30,239 commits |

Evidence is cited as `path:line` relative to each repo root.

Classification vocabulary used: Implemented and verified / Implemented but not tested (code read) / Documented but not verified / Partially implemented / Requires configuration / Requires a plugin / Requires custom development / Not supported / Unknown.

---

# Part 1 — Nod

## 1.1 Summary verdict

**Fact.** Nod is a single-owner, LLM-agent-first personal assistant ("Sidekick" in the first commit, `06a60e71`). It is a TypeScript/Node 24 Fastify server with a React web UI, an Electron desktop shell, PostgreSQL as the only datastore, pg-boss as the job queue, and sandboxed Docker containers for a browser and a shell workspace. Every unit of work, including every scheduled run, is an **agent turn**: a prompt handed to an LLM.

**Fact.** It has no domain model for obligations, debts, payments received, contacts or balances. The tables named `ledger`/`payments` are about LLM spend and card checkout in a browser, not money owed (`src/server/ledger.ts:351-389`, `src/server/payments.ts:128`).

**Verdict.** Nod is **not a viable foundation or API-first component** for this platform. It is an excellent source of **reusable ideas and (Apache-2.0) code patterns** for the scheduler, turn leasing, approvals and channel outbox. Its scheduler cannot be used without its agent runtime because the scheduler's only action is "enqueue an LLM turn".

## 1.2 Architecture

```mermaid
flowchart TD
  subgraph Clients
    W[Web UI React/Vite]
    D[Electron desktop]
    TG[Telegram bot]
    WA[WhatsApp: Cloud API or linked Baileys]
  end
  W & D -->|cookie / Bearer NOD_AUTH_TOKEN| API[Fastify server src/server/app.ts]
  TG & WA -->|webhook or polling| CH[channels.ts: channel_inbox / channel_outbox]
  CH --> TH
  API --> TH[thread.ts: turns queue, leases, fence tokens]
  SCH[schedules.ts: schedules + schedule_runs] -->|enqueueTurn| TH
  TSK[tasks.ts: tasks, next_check, wake_check] -->|resumeTurn| TH
  PRO[proactivity.ts / triage.ts] -->|enqueueTurn| TH
  BOSS[(pg-boss schema in Postgres)] --- SCH
  BOSS --- TH
  TH --> RT[runtime: pi-coding-agent session, tools.ts, skills/*.md]
  RT --> LLM[(LLM provider: OpenAI/Anthropic/... )]
  RT --> MEM[memory.ts: one MEMORY.md blob <= 256 KB in private_objects]
  RT --> APPR[approvals.ts]
  RT --> BR[browser container agent-browser]
  RT --> WS[workspace container: shell, egress firewall]
  RT --> INT[integrations.ts -> Composio proxy composio.n8n.cloud / MCP]
  API & TH & SCH & TSK & MEM & APPR --> PG[(PostgreSQL 17)]
```

| Layer | What the code shows | Evidence |
|---|---|---|
| HTTP API | Fastify; ~129 `/api/*` route registrations; SSE at `/api/events`; no OpenAPI/Swagger artifact anywhere in `src` or `package.json` | `src/server/app.ts:450-1687`, `src/server/schedules.ts:1698-1748`, grep for `openapi\|swagger` in `src` returns nothing |
| Auth | One shared secret: local access key file or `NOD_AUTH_TOKEN` (>=43 chars), presented as HttpOnly cookie or `Authorization: Bearer`; Host and Origin allow-listing; cross-site requests rejected | `src/server/access.ts:32-196`, `src/server/network.ts:28-36` |
| Tenancy | Exactly one owner. `ownerId` is the constant `'local-development'` in server mode, a UUID in desktop mode | `src/server/config.ts:9-11`; docs state "One server belongs to one person… no registration or multi-user setup" (`docs/src/content/docs/deploy/self-host.mdx`) |
| Database | PostgreSQL via `pg`; schema created inline with `CREATE TABLE IF NOT EXISTS` / `ALTER TABLE ADD COLUMN IF NOT EXISTS` at startup; no migration framework, no version table | `src/server/db.ts:67-321`, `src/server/schedules.ts:765-819`, `src/server/tasks.ts:1156-1195` |
| Queue / workers | `pg-boss` 12 in the same Postgres (`pgboss` schema); in-process workers only | `src/server/thread.ts:121-125`, `package.json` (`pg-boss: 12.38.2`) |
| Scheduler | Own `schedules` table + one pg-boss delayed job per next occurrence; see 1.4 | `src/server/schedules.ts:431-462, 643-759, 761-860` |
| Agent runtime | `@earendil-works/pi-coding-agent` session wrapped by `src/providers/pi/*`; tool catalogue in `src/runtime/tools.ts`; behaviour guided by 30 Markdown skills | `src/runtime/tools.ts:580-622, 946`, `src/runtime/skills/*/SKILL.md` |
| Memory | Single Markdown document `memory/MEMORY.md`, hard cap 256 KB, five fixed areas | `src/server/memory.ts:39`, `src/server/memory-tree.ts:16`, `src/shared/memory.ts:1` |
| Integrations | Composio through a hosted proxy (default `https://composio.n8n.cloud`), plus MCP servers; Gmail read/send goes through Composio | `src/shared/integrations.ts:3`, `src/server/composition.ts:720-728`, `src/providers/composio/gmail-message.ts`, `sent-email.ts:35-41` |
| Channels | Telegram (polling or webhook) and WhatsApp (official Cloud API **or** unofficial linked device via Baileys); both restricted to the owner's own id/number | `src/providers/chat-sdk/index.ts:403-419, 478, 496-497`, `src/providers/chat-sdk/whatsapp.ts:15`, `src/server/channel-settings.ts:23-45` |
| Deployment | Docker Compose: server, postgres, docker-socket proxy, browser, workspace, workspace-network, optional Caddy | `deployment/self-host/compose.yaml:1-221` |

## 1.3 Data model notes

All tables carry `owner_id text` but only one owner exists.

- `threads`, `turns`, `turn_events`, `messages`, `model_call_traces` — conversation and execution state. `turns` has `status`, `lease_expires_at`, `fence_token`, `retry_count`, `start_after`, and a unique index on `(owner_id, source_id)` that makes enqueueing idempotent (`src/server/db.ts:82-128`).
- `schedules(id, title, prompt, kind once|recurring, cron, run_at, time_zone, enabled, revision, next_run_at, job_id, authority jsonb, baseline_observation jsonb, watch jsonb, watch_marker, model jsonb, skipped jsonb, bot_id)` and `schedule_runs(…, job_id uuid UNIQUE, turn_id, scheduled_for, time_zone, observation jsonb, model_failed)` (`src/server/schedules.ts:766-819`). **A schedule's payload is a free-text `prompt`.** There is no foreign key to any business entity and no machine-evaluable stop condition.
- `tasks(id, title, done_when text, now_text, waiting_for jsonb, next_check timestamptz, state open|done|cancelled, result, wake_check jsonb, steps jsonb, …)` (`src/server/tasks.ts:1158-1195`). `done_when` is free text judged by the LLM. `wake_check` supports only `url_change` and `file_exists` (`src/server/tasks.ts:50-58`).
- `approvals(action, args jsonb, status, expected_revision, details, …)` (`src/server/db.ts:203-222`); statuses seen in code: pending, confirmed, executing, uncertain, completed, declined, expired (`src/server/approvals.ts:315`).
- `channel_inbox` / `channel_outbox` with provider message ids and delivery state (`src/server/channels.ts:381-400`).
- `private_objects(owner_id, object_key, version, bytes bytea)` — holds the memory document (`src/server/object-storage.ts:40-43`).
- `model_usage`, `spending_limits`, `app_actions` — LLM cost ledger and a "trust" audit trail (`src/server/ledger.ts:351-389`).
- `vault_entries`, `vault_cards`, `vault_payments` — encrypted credentials and card autofill for browser checkout (`src/server/vault.ts:459-463`, `src/server/payments.ts:128`).
- **Absent:** people/contacts table, obligation/debt table, monetary transaction table, notes/documents table, tags, embeddings/vector index (grep for `embedding|pgvector` in `src` hits only `src/web/lib/sheet-edit.ts`).

## 1.4 Scheduler implementation (the most reusable part)

Read from `src/server/schedules.ts`:

- **Persistence.** One row per schedule; exactly one pending pg-boss job per enabled schedule, id stored in `schedules.job_id`, due time in `next_run_at`. The pg-boss `send` and the row update run in the **same SQL transaction** by passing the transaction client as pg-boss's `db.executeSql` (`:431-462`).
- **Self-rescheduling chain.** `dispatch` locks the row `FOR UPDATE`, checks the job is still current (`enabled`, `job_id`, `revision`, `next_run_at` all match — `:634-641`), enqueues the next occurrence, then starts the run (`:674-757`). Editing a schedule bumps `revision`, which invalidates any in-flight job.
- **Time zones.** Per-schedule IANA zone, validated (`:322-343`), passed to pg-boss `previewSchedule(cron, { tz, from })` for next-occurrence math (`:345-353`). One-off schedules require an ISO timestamp with offset (`:86, :328-333`). DST edge behaviour is delegated to pg-boss's cron library: **Unknown, needs testing.**
- **Restart recovery.** `initialize` walks every schedule; if its stored job is not in state `created|retry|active`, it cancels and re-enqueues at the stored `next_run_at` (`:825-848`). A due-in-the-past job therefore fires once after restart.
- **Misfire policy.** Coalescing: one late run fires; later occurrences that elapsed in the meantime are computed by `missedFires` (capped at 100) and recorded as `skipped` with reason `stopped`; the run prompt gets a "was due at… started at…" note (`:393-422, :751-754`). `scheduleLateAfterMs` defines "late" (`src/shared/presentation.ts`).
- **Dedup.** `schedule_runs.job_id UNIQUE` (`:776`) plus turn `sourceId = schedule:<id>:<jobId>` under the unique index `turns_owner_source` (`:499`, `src/server/db.ts:121`). `runNow` is idempotent on a client-supplied `requestId` (`:557-563`). An already-running or waiting run suppresses a new recurring run (`:693-712`).
- **Retries.** pg-boss `retryLimit: 5, retryDelay: 15, retryBackoff: true, expireInSeconds: 60` for the dispatch job itself (`:446-452, :824`). This retries *dispatch*, not the LLM work.
- **Laptop-sleep handling.** Defers dispatch until 90 s after wake (`:49, :645-658`).
- **Thundering herd.** Deterministic per-schedule start offset up to 90 s (`:424-429`).
- **Watches.** Optional skip of a run when connected-account state marker is unchanged since last successful run (`:659-670, :732-750`).
- **Pause/resume.** `enabled` boolean via `PATCH /api/schedules/:id` (`:115-123, :1732`). **There is no "snooze until date" field.**
- **Single process.** Workers are registered in the server process (`:849-859`). pg-boss uses `SKIP LOCKED` job fetching, so two servers on one database would not double-dispatch a job, but Nod is designed for one server; multi-instance behaviour is **Unknown**.
- **Tests.** `tests/schedules.test.ts` is 4,440 lines and is skipped unless `TEST_DATABASE_URL` is set (`tests/schedules.test.ts:36`). Not run here.

**LLM coupling.** `startRun` builds the string `Scheduled task: <title>\n<prompt>\nDo this run now…` and calls `enqueueTurn(..., { source: 'schedule', background: true })` (`:496-506`). There is no other action type. When the model is flagged as failing, recurring runs are recorded as skipped with reason `paused` rather than executed (`:713-731`).

## 1.5 Turn execution and recovery

- Turns are queued in Postgres and drained by a pg-boss worker (`src/server/thread.ts:541-552, 2142-2154`).
- A running turn holds a renewable lease (`lease_expires_at`) and a monotonically increasing `fence_token`; stale writers are rejected (`:508-521, :2180-2186, :2672-2675`).
- Expired leases are detected and the turn is failed with `Interrupted.`; the owner is told whether an outside action may have been started (`:2030, :2050-2066, :2201-2218`, `turns.outside_action_at` in `src/server/db.ts:95`).
- Only read-only turns are automatically re-queued, bounded by `maxReadOnlyRetries` (`:3943-3972`). Turns that may have caused side effects are **not** retried — a sound, conservative design.

## 1.6 Capability table

| Capability | Classification | Evidence / note |
|---|---|---|
| What it is: single-owner LLM assistant | Implemented but not tested (code read) | `src/server/config.ts:9-11`, `src/server/schedules.ts:496-506` |
| Agent architecture (turns, sub-tasks, bots, skills) | Implemented but not tested (code read) | `src/server/thread.ts`, `src/server/tasks.ts`, `src/runtime/tools.ts:946`, `src/server/db.ts:161-168` |
| Persistent memory store | Implemented but not tested (code read) | One Markdown blob in Postgres, 256 KB cap: `src/server/memory-tree.ts:16, 332-350`; "Memory is full. Forget a note first." |
| Memory retrieval | Implemented but not tested (code read) | Keyword scoring, top 10 (`src/server/memory-tree.ts:394-416`); LLM-planned recall over notes + message history (`src/server/memory-recall.ts:10-22`); Postgres FTS on messages, English config only (`src/server/db.ts:285`). No embeddings |
| Memory import/export API | Implemented but not tested (code read) | `GET /api/memory/export`, `POST /api/memory/import`, `POST /api/memory/notes` |
| Arbitrary note/document/second-brain storage | Not supported | Five fixed areas (about, preferences, people, routines, lessons), notes <= 4,000 chars (`src/shared/memory.ts:1-2`) |
| Scheduled background tasks | Implemented but not tested (code read) | Section 1.4 |
| Scheduler restart recovery | Implemented but not tested (code read) | `src/server/schedules.ts:825-848` |
| Scheduler misfire coalescing + skip log | Implemented but not tested (code read) | `src/server/schedules.ts:393-422` |
| Scheduler dedup / idempotency | Implemented but not tested (code read) | `src/server/schedules.ts:499, 776`; `src/server/db.ts:121` |
| Per-schedule IANA time zone | Implemented but not tested (code read) | `src/server/schedules.ts:322-353` |
| Schedules without an LLM | Not supported | Only action is `enqueueTurn` (`src/server/schedules.ts:496`) |
| Follow-up workflows | Partially implemented | Prompt-driven: recurring schedule + `schedule_pause` tool, or task `next_check`/`wake_check` (`src/server/tasks.ts:902-1041`). Stop condition is LLM judgement of free-text `done_when` |
| Track ONE obligation until a real-world condition, then stop | Partially implemented | Possible only as LLM behaviour; no entity, no deterministic predicate except `url_change`/`file_exists` (`src/server/tasks.ts:50-58`) |
| Snooze until date then resume | Not supported | Only `enabled` boolean; would need the LLM to create a one-off schedule that re-enables another |
| Financial obligations / partial repayments / balance | Not supported | No tables; `personal-finance` is a Markdown skill only (`src/runtime/skills/personal-finance/SKILL.md`) |
| People / relationships model | Not supported | Only free-text notes in memory area `people` |
| Browser automation | Implemented but not tested (code read) | `agent-browser` dep, `Dockerfile.browser`, `src/runtime/browser-run.ts` (937 lines), handoff routes `src/server/app.ts:1452-1666` |
| Email integration | Requires configuration | Gmail via Composio; default proxy is a hosted n8n service (`src/shared/integrations.ts:3`). No IMAP/SMTP code in `src/server` |
| Telegram | Requires configuration | Bot token; polling or webhook; one allowed user id (`src/providers/chat-sdk/index.ts:403-406, 461`) |
| WhatsApp (official Cloud API) | Requires configuration | `graph.facebook.com`, access token, app secret, phone number id (`src/providers/chat-sdk/index.ts:478`, `settings.ts:203-230`) |
| WhatsApp (unofficial, linked device) | Requires configuration | `@whiskeysockets/baileys` 7.0.0 (`src/providers/chat-sdk/whatsapp.ts:15`); gated by `WHATSAPP_POLICY_CONFIRMED=true` (`src/server/channel-settings.ts:179-180`). Account-ban risk is inherent to unofficial clients |
| Messaging third parties over WhatsApp/Telegram | Not supported | Channels are owner-to-assistant only (`allowedSenderIds`, `src/providers/chat-sdk/index.ts:496-497`) |
| Human approval | Implemented but not tested (code read) | `approvals` table and state machine (`src/server/approvals.ts`, 1,343 lines; `tests/approvals.test.ts`, 6,757 lines); approval buttons delivered to channels (`channel_outbox.approval_delivery`, `src/server/channels.ts:398-399`) |
| Task execution recovery | Implemented but not tested (code read) | Section 1.5 |
| REST API usable by an external app | Partially implemented | Routes exist and accept Bearer token, but they are the web UI's private API: no OpenAPI, no versioning, no stability contract |
| Documented OpenAPI surface | Not supported | No spec file found |
| Multi-user / workspace isolation between users | Not supported | Single owner constant |
| Sandbox isolation of agent actions | Implemented but not tested (code read) | Containers with `cap_drop: [ALL]`, `no-new-privileges`, read-only rootfs, separate networks, Docker socket reachable only through a filtering proxy (`deployment/self-host/compose.yaml:22, 70-86, 88-164`) |
| Secrets vault | Implemented but not tested (code read) | `NOD_VAULT_KEY`, `src/server/vault-crypto.ts`, key rotation script (`package.json` `rotate:vault-key`) |
| Linux/Docker self-host | Documented but not verified | `deployment/self-host/{compose.yaml,install.sh,setup.sh,backup.sh,restore.sh}`; CI job runs `deployment/self-host/check.mjs` (`.github/workflows/ci.yml:267`) |
| Server release artifacts | Partially implemented | Docs say public Releases list only desktop builds; server bundles are CI artifacts that expire after 14 days, otherwise build from source (`docs/src/content/docs/deploy/self-host.mdx`) |
| Telemetry | Requires configuration | PostHog; enabled by default when `NODE_ENV=production` unless `NOD_ANALYTICS_ENABLED=false` (`src/server/analytics.ts:47-52`); the self-host `.env.example` sets it to `false` (`deployment/self-host/.env.example:8`) |
| Operation with no cloud account at all | Partially implemented | Server installs without a model key, but nothing useful runs without an LLM; local/OpenAI-compatible endpoints are configurable (`.env.example` `OPENAI_COMPATIBLE_BASE_URL`). Connected apps need Composio |

## 1.7 License and reuse analysis

- **License.** Apache-2.0 (`LICENSE`, `package.json:4`, `NOTICE`). One file, `src/providers/local-speech/phonemizer-worker.ts`, is GPL-3.0-or-later (`NOTICE`) — avoid copying the local-speech provider.
- **Reuse code:** permitted. Good candidates to study or port: `src/server/schedules.ts` (transactional pg-boss chain, revision fencing, misfire coalescing), `src/server/thread.ts` lease/fence logic, `src/server/channels.ts` inbox/outbox, `src/server/approvals.ts`, `src/server/access.ts`. These files are tightly coupled to the `turns` model, so expect adaptation, not drop-in use.
- **Fork:** not recommended. 60k lines of server code organised around LLM turns; version 0.1.0; three months old; ~1,000 commits in a single month (2026-11), so merge churn would be severe; schema has no migrations.
- **Use as external service:** not recommended as a system of record. Could at most be an optional "agent front-end" that calls our REST API through an MCP server (`POST /api/apps/mcp` exists) — **Unknown, needs testing**.
- **Reuse ideas:** yes — strongly. See 1.4 and 1.5.
- **Dependency note.** `@whiskeysockets/baileys` is an unofficial WhatsApp client; `@earendil-works/pi-coding-agent` is the agent core. Their licences were not inspected (not vendored in the clone): **Unknown**.

## 1.8 Maturity observations

- Tests: 39 files under `tests/`, ~132,800 lines total; largest are `thread.test.ts` (20,122), `pi.test.ts` (17,225), `integrations.test.ts` (17,153). Database tests are opt-in via `TEST_DATABASE_URL`.
- CI: 12 workflows including `ci.yml`, `security.yml`, `self-host-bundle.yml`, `evals.yml`; gitleaks config present; an `evals/` tree of 555 files for LLM behaviour.
- Quality signals are high for the age, but the product is pre-1.0 and moving fast. The Linux desktop build is described as a "Flatpak preview" (`docs/src/content/docs/index.mdx:77`).

## 1.9 Resource footprint

- **Documented but not verified:** "Start with two CPU cores, 8 GB of memory, and 50 GB of disk" (`docs/src/content/docs/deploy/self-host.mdx`).
- Compose memory **limits** (ceilings, not measurements): server 2 g, browser 3 g, workspace 2 g, runtime proxy 128 m, workspace-network 64 m (`deployment/self-host/compose.yaml:36, 86, 101, 132, 158`).
- Actual idle RAM: **Unknown** — needs measurement.

## 1.10 Scenario assessment (Nod)

| Scenario | Out of the box | Notes |
|---|---|---|
| A — daily reminder until marked paid | Partially (LLM-dependent) | Recurring schedule sends daily; stopping requires the owner to tell the assistant, which then calls `schedule_pause`. No "paid" state exists; correctness depends on the model |
| C — S/500 loan, partial repayments, balance from transactions | Not supported | No ledger. The model could keep numbers in a memory note — unacceptable for financial integrity |
| D/E — daily provider follow-up, approved WhatsApp sends, dedup, failure notice | Partially | Approval state machine and schedule dedup exist; but WhatsApp channel talks only to the owner, so sending to a provider would need browser automation or a connected app. Failure notices exist for interrupted turns |
| I — restart without lost/duplicated schedules | Implemented but not tested (code read) | `src/server/schedules.ts:825-848, 776`; strongest area |
| J — LLM outage | Schedules keep ticking but do nothing useful | Dispatch is deterministic; the run itself is an LLM turn; repeated model failure records `paused` skips (`:713-731`). **Fails the "AI never required for core logic" principle** |
| K — snooze until Friday then resume daily | Not supported natively | Would be an LLM-orchestrated pause + one-off schedule |

## 1.11 Scores (Nod)

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 2 | Curated 256 KB note file with provenance and LLM recall; no general capture, no embeddings, hard size cap |
| Task & obligation management | 1 | Tasks are agent work items with free-text `done_when`; no obligation entity |
| Conditional follow-up engine | 2 | Robust scheduler mechanics, but conditions are evaluated by an LLM and there is no snooze/escalation model |
| Financial obligations & partial payments | 0 | Nothing in schema or code |
| People & relationships | 1 | Free-text notes in a `people` memory area only |
| API & extensibility | 2 | Many REST routes with bearer auth, but private, undocumented, single-owner; extensibility is via MCP/skills aimed at the agent |
| Linux/Docker deployment | 3 | Hardened Compose stack and install/backup/restore scripts exist; untested here; heavy; no persistent server release artifacts |
| Reliability & data integrity | 3 | Transactional enqueue, leases, fence tokens, unique run keys, conservative retry; but no migrations framework and pre-1.0 |
| Resource efficiency | 1 | Documented starting point 8 GB RAM; headless browser + workspace containers always on |
| License & reuse compatibility | 5 | Apache-2.0 (one GPL file to avoid) |

## 1.12 Open questions (Nod)

1. Does the scheduler behave correctly across DST transitions and with two server processes on one database? (needs a Postgres test run of `tests/schedules.test.ts` plus a custom case)
2. Real idle and peak RAM of the self-host stack.
3. Can an external REST API be attached as an MCP server so Nod acts as an optional conversational front-end? (`POST /api/apps/mcp`)
4. Licences of `pi-coding-agent`, `agent-browser`, `baileys`.
5. Is a self-hosted Composio (or no Composio) configuration workable for Gmail?

---

# Part 2 — n8n

## 2.1 Summary verdict

**Fact.** n8n is a mature general-purpose workflow automation server. In this checkout it ships a **database-backed durable scheduler** (`packages/@n8n/scheduler`) that is on by default and replaces the older in-memory cron timers for Schedule Trigger nodes, a persisted Wait mechanism, Bull/Redis queue mode, error workflows, node-level retries, "send and wait" human-in-the-loop operations for Telegram and WhatsApp, and an API-key-protected public REST API.

**Verdict.** n8n should **not** be the engine that owns follow-up business rules ("remind daily until paid; pause until Friday; escalate after N attempts; change cadence after the deadline"). Those rules are per-obligation state machines whose state must live next to the obligation and its transaction ledger and be queryable, editable and testable through our own API. n8n is appropriate as an **optional, external integration/automation layer** that reacts to events our backend emits (webhooks) and calls our REST API. A dedicated application-level scheduler — a `follow_up_policy` row with `next_fire_at`, driven by a Postgres-backed job queue — is the right home for the rules. Licence terms also rule out embedding n8n in a product offered to others.

## 2.2 Architecture

```mermaid
flowchart TD
  ED[Editor UI / Public API v1 / Webhooks] --> MAIN[main process packages/cli]
  MAIN --> DB[(Postgres or SQLite: workflow_entity, execution_entity, scheduled_job, scheduled_task, lease)]
  subgraph Durable scheduler in main
    MAT[materializer: jobs -> tasks] --> EXE[executor: claim due tasks FOR UPDATE SKIP LOCKED]
    REA[reaper: recover stranded tasks] --> EXE
    RET[retention]
  end
  DB --- MAT
  EXE -->|ScheduleTriggerTaskHandler.runWorkflow + deduplicationKey| RUN[WorkflowRunner]
  WT[WaitTracker: poll waitTill every 60 s, leader only] --> RUN
  RUN -->|EXECUTIONS_MODE=regular| INPROC[in-process WorkflowExecute]
  RUN -->|EXECUTIONS_MODE=queue| Q[(Redis + Bull 4.16)]
  Q --> WK[worker processes]
  INPROC & WK --> NODES[nodes-base: Telegram, WhatsApp Cloud, Wait, IF/Switch, HTTP, ...]
  INPROC & WK --> ERR[error workflow on failure]
  EE[multi-main leader election .ee] -.licence-gated.-> MAIN
```

| Layer | Evidence |
|---|---|
| DB types | `sqlite` or `postgresdb` only (`packages/@n8n/config/src/configs/database.config.ts:157`) |
| Execution mode | `EXECUTIONS_MODE` default `regular` (in-process); `queue` uses Bull (`packages/@n8n/config/src/configs/executions.config.ts:99-100`; `packages/cli/package.json:240` `bull 4.16.4`; `packages/cli/src/scaling/scaling.service.ts:129`). Note: it is **Bull, not BullMQ** |
| Durable scheduler | `packages/@n8n/scheduler/src/{materializer,executor,reaper,retention,recurrence,provisioning,reconciliation}`; entities `scheduled-job.ts`, `scheduled-task.ts`; host wiring `packages/cli/src/scheduling/durable-scheduler.ts:57` (runs only on `instanceType === 'main'`) |
| Leases | `packages/@n8n/leases`, entities `lease.ts`, `lease-session.ts` |
| Wait | `packages/cli/src/wait-tracker.ts`, `packages/nodes-base/nodes/Wait/Wait.node.ts` |
| Public API | `packages/cli/src/public-api/v1/` (OpenAPI root `openapi.yml`, per-handler `spec/paths/*.generated.yml`) |
| Docker | `docker/images/{n8n,n8n-base,runners,engine}`, installer stack `docker/get-n8n-compose.yml` |

## 2.3 Cron / schedule semantics (read from code)

- **Defaults.** `N8N_SCHEDULER_ENABLED` defaults to `true` (`packages/@n8n/config/src/configs/scheduler.config.ts:38-39`) and `N8N_USE_WORKFLOW_PUBLICATION_SERVICE` defaults to `true` (`packages/@n8n/config/src/configs/workflows.config.ts:65-66`). Both must be on for Schedule Trigger and legacy Cron nodes to be diverted to durable jobs (`packages/cli/src/scheduling/schedule-trigger-node/schedule-trigger-job-registrar.ts:120-133, 143-152`). With either off, the legacy in-memory engine is used and a restart drops timers. The enabling flag is marked `@deprecated` because durable is the intended only path.
- **Persistence.** Rules become `scheduled_job` rows on workflow activation and are deleted only on deactivation, never on shutdown or leader stepdown (`…job-registrar.ts:96-100`). Upcoming occurrences are materialised into `scheduled_task` rows 60 s ahead, every 10 s; the executor polls every 5 s (`scheduler.config.ts:53-54, 61-62, 86-87`).
- **Missed executions while down.** Governed by a per-node misfire policy. **Default is `skip`** — missed runs are not replayed (`…job-registrar.ts:422-431`; UI parameter "If Execution Is Missed", default `skip`, `packages/nodes-base/nodes/Schedule/ScheduleTrigger.node.ts:447-466`, node version >= 1.4). Opt-in `coalesce` (one late run per rule) or `coalesce_owner` (one late run per trigger node). An occurrence inside the grace window (default 60 s, `packages/@n8n/constants/src/scheduler.ts:124`; `N8N_SCHEDULER_MISFIRE_GRACE`, `scheduler.config.ts:345-346`) simply runs late. Policy semantics are described in `packages/@n8n/scheduler/README.md:187-221` — **Documented but not verified** beyond the registrar mapping.
- **Time zones.** Workflow-level `settings.timezone`, falling back to the instance `GENERIC_TIMEZONE` (`…job-registrar.ts:171, 388-393`; `…task-handler.ts:83-87`). The zone is per workflow, not per rule or per end user. DST behaviour: **Unknown, needs testing.**
- **Duplicate firing.** Tasks are claimed with `FOR UPDATE SKIP LOCKED` on Postgres (`packages/@n8n/db/src/repositories/scheduled-task.repository.ts:414-418, 893, 987`; `scheduled-job.repository.ts:121`). The resulting execution carries `deduplicationKey = <jobId>:<scheduledFor ISO>` (`…schedule-trigger-task.ts:14-17`) protected by a partial unique index on `execution_entity.deduplicationKey` (`packages/@n8n/db/src/entities/execution-entity.ts:38-40, 110`). Delivery is at-least-once with a dedup guard. A code comment records a known gap: an "engine v2" run writes no execution row, so a redelivered occurrence can start a second run (`…task-handler.ts:108-110`, `TODO(CAT-4078)`). Whether engine v2 is active by default: **Unknown.**
- **SQLite.** The repositories branch on `isPostgres` (`scheduled-task.repository.ts:145-158`); SQLite claiming semantics were not traced: **Unknown.** Postgres is the safer choice.
- **Task retries.** `N8N_SCHEDULER_MAX_ATTEMPTS` default 5, lease 60 s, reaper every 30 s (`scheduler.config.ts:113-114, 143-144, 314-315`).
- **Multiple main instances / leader election.** `packages/cli/src/scaling/multi-main-setup.ee.ts` is enterprise-licensed, and startup refuses multi-main without the licence feature (`packages/cli/src/commands/start.ts:239, 422-448`). For a home server this is irrelevant: one main instance is the supported community topology.

## 2.4 Wait, approvals, retries, errors

- **Wait node.** Resume modes: after interval, at specified time, on webhook call, on form submission (`packages/nodes-base/nodes/Wait/Wait.node.ts:316-341`). It calls `putExecutionToWait(waitTill)` (`:636`); indefinite wait is the sentinel year 3000 (`packages/workflow/src/constants.ts:7`). Execution data and `waitTill` are stored in the database; `WaitTracker` polls every 60 s for executions due within 70 s and sets in-memory timers (`packages/cli/src/wait-tracker.ts:83-138`; `packages/@n8n/db/src/repositories/execution.repository.ts:991-1012`). Because the source of truth is the DB row, waits survive restarts; an overdue wait resumes on the first poll after start. Resume is guarded by a claim (`ResumeAttemptService.claim`, `wait-tracker.ts:164-178`).
- **Implication.** "Loop: send → wait 1 day → check → repeat" is expressible, but it yields one long-lived execution per obligation whose state is serialized execution data. Changing cadence, snoozing, or cancelling means finding and manipulating that execution from outside — awkward and opaque.
- **Send and wait (human approval).** Implemented for Telegram, WhatsApp, Slack, Discord, Email, Gmail/Google Chat, Microsoft, GitHub, Form (`grep sendAndWait packages/nodes-base/nodes`); Telegram `Telegram.node.ts:314, 2093`; WhatsApp `WhatsApp.node.ts:138`. Uses a wait + resume webhook, so the n8n instance must be reachable from the approver.
- **Node retries.** `retryOnFail` with `maxTries` clamped to 2–5 and `waitBetweenTries` clamped to 0–5000 ms (`packages/core/src/execution-engine/workflow-execute.ts:1926-1933, 2693-2731`). Suitable for transient errors only; no day-scale backoff.
- **Error workflow.** `settings.errorWorkflow` or an Error Trigger node is run on failure (`packages/cli/src/execution-lifecycle/execute-error-workflow.ts:35-126`).
- **Crash recovery.** Executions interrupted by a crash are marked `crashed`; they are not re-run automatically (`packages/cli/src/executions/execution-crash.service.ts:15-19`; `execution-recovery.service.ts:58-72` auto-deactivates a workflow whose last N executions all crashed). A reminder that crashed mid-send is therefore neither retried nor guaranteed unsent.
- **Execution history.** Persisted; pruned by default after 336 h (`executions.config.ts:115-120`) — business history must not rely on it.

## 2.5 Telegram and WhatsApp nodes

- **Telegram.** Bot API node plus trigger that registers a webhook with `setWebhook` (`packages/nodes-base/nodes/Telegram/TelegramTrigger.node.ts:260-278`) — requires a public HTTPS URL (**Requires configuration**).
- **WhatsApp.** Official **WhatsApp Business Cloud API** only: `https://graph.facebook.com/v13.0/` (`packages/nodes-base/nodes/WhatsApp/GenericFunctions.ts:21`; credentials `WhatsAppApi.credentials.ts:44`, `WhatsAppBotApi.credentials.ts:66`). No unofficial client in `nodes-base`. Template messages are fetched from the business account (`WhatsApp.node.ts:97-109`). Requires a Meta business app and phone number.

## 2.6 Public REST API

- OpenAPI-described, API key in header `X-N8N-API-KEY` (`packages/cli/src/public-api/v1/openapi.yml:176`); can be disabled with `N8N_PUBLIC_API_DISABLED` (`packages/@n8n/config/src/configs/public-api.config.ts:75`).
- Handlers: workflows (create/update/delete/activate/deactivate/publish/unpublish/archive/transfer/history), executions (list/get/delete/retry/stop/tags), credentials, tags, variables, projects, users, data-tables, source-control, audit, and others (`packages/cli/src/public-api/v1/handlers/*`, `…/workflows/spec/paths/*.generated.yml`, `…/executions/spec/paths/*.generated.yml`).
- **There is no "run this workflow now with this payload" endpoint** in the workflow or execution path specs. External systems start workflows through Webhook trigger nodes. Some handlers (variables, projects, source-control) relate to licence-gated features — per-endpoint gating was not traced: **Unknown.**

## 2.7 Capability table

| Capability | Classification | Evidence / note |
|---|---|---|
| Cron/interval scheduling | Implemented but not tested (code read) | `ScheduleTrigger.node.ts`; durable registrar |
| Durable schedules across restart | Implemented but not tested (code read) | `schedule-trigger-job-registrar.ts:96-100`; requires both default-on flags |
| Catch-up of missed runs | Requires configuration | Default `skip`; set node option to `coalesce` (`ScheduleTrigger.node.ts:447-466`) |
| Time zone per workflow | Implemented but not tested (code read) | `…job-registrar.ts:388-393` |
| Time zone per user/reminder | Requires custom development | One zone per workflow |
| No duplicate firing, single main | Implemented but not tested (code read) | Claim + dedup key, section 2.3 |
| Multi-main HA / leader election | Requires a plugin (enterprise licence) | `multi-main-setup.ee.ts`; `start.ts:422-448` |
| Event-driven workflows (webhooks) | Implemented but not tested (code read) | Webhook node; standard feature, not re-audited in depth |
| Conditional branches | Implemented but not tested (code read) | IF/Switch nodes in `nodes-base` (not re-audited in depth) |
| Node retries | Implemented but not tested (code read) | `workflow-execute.ts:1926-1933`; max 5 tries, max 5 s apart |
| Error workflows | Implemented but not tested (code read) | `execute-error-workflow.ts:35-126` |
| Persisted long waits | Implemented but not tested (code read) | `wait-tracker.ts:83-138`, `execution.repository.ts:991-1012` |
| Human approval (send and wait) | Requires configuration | Telegram/WhatsApp credentials and a reachable n8n URL |
| Queue execution | Requires configuration | `EXECUTIONS_MODE=queue` + Redis; Bull 4 |
| Execution history | Implemented but not tested (code read) | Pruned after 14 days by default |
| Automatic re-run of crashed executions | Not supported | Marked `crashed` only |
| Public REST API with OpenAPI | Implemented but not tested (code read) | Section 2.6 |
| Trigger a workflow via public API | Not supported | Use Webhook node instead |
| Telegram | Requires configuration | Bot token + public webhook URL |
| WhatsApp | Requires configuration | Official Cloud API only |
| "Remind daily until paid" per obligation | Requires custom development | Must be modelled as workflows + external state |
| Loan ledger, partial repayments, balance | Requires custom development | n8n has no domain model; data tables are generic rows |
| Snooze / change cadence / escalate per obligation | Requires custom development | No first-class concept |
| Personal memory / people | Not supported | Out of scope for n8n |
| Works with no LLM | Implemented but not tested (code read) | Core engine has no LLM dependency; AI lives in separate packages (`@n8n/nodes-langchain`, `instance-ai`, `agents`) |
| Docker deployment | Documented but not verified | `docker/images/n8n`, `docker/get-n8n-compose.yml` (installer stack also starts sandbox services, a privileged DinD runner at `:65-66`, task runners and SearXNG) |
| Telemetry | Requires configuration | `N8N_DIAGNOSTICS_ENABLED` defaults to `true` (`packages/@n8n/config/src/configs/diagnostics.config.ts:17-18`) |
| Idle RAM | Unknown | No figure found in the repository; needs measurement |

## 2.8 Should n8n own the follow-up rules?

| Requirement | In n8n | In an application-level scheduler |
|---|---|---|
| State per obligation (attempt count, next fire, snoozed-until, status) | Hidden in execution data, static data, or generic data tables | Columns on `follow_up_policy`, in the same transaction as the ledger |
| "Until paid" | Each run must call back to our API to check balance; or a waiting execution must be cancelled from outside | `WHERE obligation.status = 'open'` evaluated at fire time |
| Snooze until Friday | Deactivate/alter a workflow or manipulate a waiting execution | `UPDATE … SET next_fire_at = …` |
| Change cadence after deadline, escalate after N attempts | Branching inside a shared workflow reading external counters | Pure function `next_fire(policy, now, attempts)`; unit-testable |
| Thousands of independent reminders | One schedule per workflow; n8n is not designed for one workflow per obligation | One row per policy |
| Missed-run semantics | Default skip; coalesce is opt-in per node | We choose: fire once late, record skipped |
| Idempotent send | Dedup key exists for schedule occurrences only; crash mid-run is not retried | Outbox row with unique `(policy_id, scheduled_for)` |
| Audit / history | Pruned executions | Permanent `follow_up_attempt` table |
| Testability / versioning | JSON workflows edited in a UI | Code + migrations |
| Licence | Sustainable Use License | Ours |

**Recommendation.** Build the follow-up engine in the application (Nod's `schedules.ts` and n8n's `@n8n/scheduler` README are both good design references: write-ahead occurrences, claim with `SKIP LOCKED`, lease + reaper, `(job, scheduledFor)` dedup key, explicit misfire policy). Offer n8n as an optional adapter: our backend emits signed webhooks (`obligation.reminder_due`, `obligation.settled`, `delivery.failed`) and exposes REST; users who already run n8n can wire extra automations.

## 2.9 License analysis

**Fact.** `LICENSE.md`: everything is under the **Sustainable Use License 1.0** except files with `.ee.` in the filename or `.ee` in a directory name, which fall under `LICENSE_EE.md` (the n8n Enterprise License). The SUL grant is limited: "You may use or modify the software only for your own internal business purposes or for non-commercial or personal use. You may distribute the software or provide it to others only if you do so free of charge for non-commercial purposes." `LICENSE_EE.md`: enterprise files "may only be used in production" with a valid Enterprise licence; copying for development and testing is allowed.

Enterprise-licensed areas found by path: `packages/cli/src/modules/*.ee` (source-control, external-secrets, ldap, log-streaming, provisioning, dynamic-credentials, promotions, workflow-reviews, instance-reporting), `packages/cli/src/evaluation.ee`, `environments.ee`, `sso.ee`, `permissions.ee`, `packages/cli/src/scaling/{multi-main-setup,worker-status.service,worker-pools.service,pool-config.service}.ee.ts`, `packages/@n8n/ai-workflow-builder.ee`, `packages/modules/log-streaming.ee`, `.ee` files inside `packages/@n8n/db`, `@n8n/permissions`, `frontend/editor-ui`, and the Evaluation nodes in `nodes-base`. The durable scheduler (`packages/@n8n/scheduler`) and basic queue mode (`scaling.service.ts`) are **not** `.ee`.

| Use | Assessment (not legal advice) |
|---|---|
| (a) Personal, self-hosted, internal use | Permitted by the SUL text ("personal use", "own internal business purposes"). Avoid enabling `.ee` features without a licence |
| (b) Embedding n8n in a product offered to others | Not permitted commercially under the SUL: provision to others is allowed only free of charge and for non-commercial purposes. A commercial or hosted offering that bundles n8n needs a separate agreement with n8n GmbH. Even a free distribution inherits the SUL, which is not an OSI open-source licence and would constrain our own project's licensing story |
| Copying n8n source (e.g. `@n8n/scheduler`) into our codebase | Derivative work under the SUL; same restrictions follow the code. **Reuse the ideas, not the code** |
| Fork | Same restriction; not advisable |
| Use as an external, optional service the user installs themselves | Clean: our code only speaks HTTP to it |

## 2.10 Maturity observations

- Very large, professionally run monorepo: 30k commits, Turbo/pnpm workspace, vitest workspaces, Stryker mutation testing configured for the scheduler package (`packages/@n8n/scheduler/stryker.config.mjs`), dedicated "deviations" tests comparing durable vs legacy scheduling (`packages/cli/src/scheduling/schedule-trigger-node/__tests__/schedule-trigger-job-registrar.deviations.test.ts`).
- The durable scheduler is new relative to n8n's history and still carries transition flags and a known duplicate-run TODO for engine v2 (`schedule-trigger-task-handler.ts:108-110`).
- Requires Node >= 26 in this checkout (`package.json` engines).

## 2.11 Scenario assessment (n8n)

| Scenario | Out of the box | Notes |
|---|---|---|
| A — daily reminder until marked paid | Custom workflow required | Schedule Trigger → HTTP call to our API for open obligations → send. "Paid" state must live outside n8n |
| C — loan with partial repayments and balance | Custom development | No ledger; n8n could only relay messages |
| D/E — provider follow-up with approval, WhatsApp, dedup, failure notice | Custom workflow required | Send-and-wait approval and WhatsApp Cloud node exist; dedup across days and "until invoice received" need external state; error workflow gives failure notification |
| I — restart, no lost/duplicated schedules | Implemented but not tested (code read) | Durable scheduler + dedup key; missed runs skipped unless the node is set to `coalesce`; in-flight executions at crash become `crashed` and are not retried |
| J — LLM outage | Unaffected | Scheduling and non-AI nodes have no LLM dependency |
| K — snooze until Friday then resume daily | Custom development | No per-item snooze; implement in our scheduler |

## 2.12 Scores (n8n)

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 0 | Not a memory system |
| Task & obligation management | 0 | No domain model |
| Conditional follow-up engine | 2 | Strong generic primitives (durable cron, waits, branches, approvals) but no per-item policy state; rules would be scattered across workflow JSON |
| Financial obligations & partial payments | 0 | None |
| People & relationships | 0 | None |
| API & extensibility | 4 | OpenAPI public API, webhooks, hundreds of nodes; no run-workflow endpoint |
| Linux/Docker deployment | 4 | First-class Docker images and installer; not run here |
| Reliability & data integrity | 3 | Durable claim/lease/dedup design read in code; crashed executions not retried; default skip on misfire; untested here |
| Resource efficiency | 2 | Heavy Node monolith; idle RAM unknown; queue mode adds Redis and workers |
| License & reuse compatibility | 2 | Fine for personal self-hosting; blocks commercial embedding and code reuse |

## 2.13 Open questions (n8n)

1. Measured idle RAM/CPU of a single main instance with Postgres on the target home server.
2. Does the durable scheduler behave identically on SQLite (claiming without `SKIP LOCKED`)?
3. Is "engine v2" enabled by default, and does the `CAT-4078` duplicate-run gap apply to Schedule Triggers in practice?
4. DST behaviour of `cron` / `recurring_cron` kinds.
5. Which public-API endpoints return licence errors on a community instance?

---

# Part 3 — Cross-cutting conclusions for the architecture report

| Question | Answer from this workstream |
|---|---|
| Is Nod a viable self-hosted API-first alternative? | No. Single-owner, LLM-required, private undocumented API, no obligation/ledger/people model. Reuse ideas and selected Apache-2.0 patterns |
| Can Nod's memory and scheduler be reused independently of its interface? | Not as components. Memory is one 256 KB Markdown blob curated by an LLM; the scheduler's only action is enqueueing an LLM turn. Both are valuable as design references |
| Should we use n8n or build our own scheduler? | Build our own application-level follow-up scheduler on Postgres. Keep n8n as an optional external automation adapter over webhooks/REST |
| What to copy conceptually | Transactional "enqueue next occurrence + update row" (Nod `schedules.ts:431-462`); revision fencing (`:634-641`); coalescing misfire with skip log (`:393-422`); leases + fence tokens for work items (Nod `thread.ts:508-521`); write-ahead tasks, claim/lease/reaper, `(jobId, scheduledFor)` dedup, explicit misfire policy enum (n8n `@n8n/scheduler`); inbox/outbox per channel (Nod `channels.ts:381-400`); approval state machine with `uncertain` state for unknown side-effect outcome (Nod `approvals.ts:315`) |
| What to avoid | LLM in the critical path of reminders; unofficial WhatsApp clients for outbound third-party messaging; inline `ALTER TABLE` schema management; storing business state in workflow execution data; copying SUL-licensed code |
