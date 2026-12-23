# Notebook 04 — Super Productivity and tududi

Workstream: technical due diligence of `johannesjo/super-productivity` and `chrisvel/tududi` as candidate foundations for a self-hosted, API-first personal memory + obligations + follow-up platform.

- Date of inspection: 2026-12-22
- Method: source inspection of local clones (not READMEs), plus a live run of the tududi backend as a plain Node process against a throwaway PostgreSQL 16 instance. Super Productivity was **not** run; everything about it is from code reading.
- Path convention: all `path:line` references are relative to the respective repo root.

| Repo | HEAD inspected | Commits | First commit | Commits in last 90 days | License file |
|---|---|---|---|---|---|
| super-productivity | `21b03479a182` (2026-12-22) | 23,567 | 2016-12-30 | 1,441 | MIT (`LICENSE`, © 2018 Johannes Millan) |
| tududi | `78b3c40a8eec` (2026-12-22), `package.json` version `v2.1.8` | 1,683 | 2023-11-13 | 417 | MIT (`LICENSE`, "Tududi Developers") |

Classification vocabulary used below (exactly one per capability): **Implemented and verified** (I ran it) / **Implemented but not tested** (code read) / **Documented but not verified** / **Partially implemented** / **Requires configuration** / **Requires a plugin** / **Requires custom development** / **Not supported** / **Unknown**.

---

## Part 1 — tududi

### 1.1 Summary verdict

**tududi is a real server-side backend, and the closest thing in this workstream to a reusable task layer.** It is a Node/Express + Sequelize + PostgreSQL monolith with a versioned REST API (`/api/v1`), bearer API tokens, an in-process cron scheduler whose reminder state lives in the database, per-user Telegram bots, outbound signed webhooks, an MCP server, and a `people` entity. I ran it and confirmed that reminders fire once, survive a restart without loss or duplication, that recurring tasks advance on completion with a completion history, and that overdue tasks are re-notified until done.

It is **not** an obligation or follow-up engine:

- There is no money/ledger concept anywhere in the domain model (the only "billing" code is the project's own SaaS subscription billing).
- "Follow up until it actually happens" exists only as a fixed, non-configurable side effect of the overdue-task job. There is no per-task follow-up policy, cadence, escalation, or stop condition other than task status.
- Snooze is limited: `defer_until` cannot be later than the due date (verified), so "snooze until Friday" on an overdue item means moving the due date.

Three things to weigh before depending on it:

1. **PostgreSQL only.** Despite the project's SQLite origins, the current code hard-codes `dialect: 'postgres'` (`backend/config/db.js:31`) and uses PostgreSQL advisory locks for jobs. SQLite support was replaced in September 2026 (`git log`: "feat(db): add PostgreSQL support alongside SQLite (#1466)", then "refuse to start on PostgreSQL over a populated SQLite database (#1469)"; `docs/30-moving-to-postgres.md`).
2. **Single-maintainer velocity.** `git shortlog --since='1 year ago'`: 665 + 157 commits from the same author under two names, next human contributor 8. 417 commits in the last 90 days. A fork would diverge quickly.
3. **Hosted-SaaS code is interwoven** (billing, trials, plans, landing page, waitlist, blog). Guards are documented as no-ops when hosted mode is off (`backend/middleware/entitlements.js:8-9`), and my self-hosted run was not gated, but it is extra surface.

**Recommended role: run as an external service behind our own backend (task/inbox/notes layer), or mine it for ideas. Do not make it the source of truth for obligations, money, or follow-up policy.**

### 1.2 Architecture

| Layer | What it is | Evidence |
|---|---|---|
| HTTP | Express app, routes mounted under both `/api` and `/api/v1` | `backend/app.js:559-621` |
| Auth | Session cookie + CSRF (lusca) for the web app; `Authorization: Bearer tt_…` API tokens skip CSRF; OIDC SSO; TOTP MFA; OAuth 2 authorization server for MCP clients | `backend/middleware/auth.js:66-71`, `backend/middleware/csrf.js:8-12`, `backend/modules/oidc/`, `backend/modules/mfa/`, `backend/modules/oauth/` |
| Domain modules | ~47 feature modules, mostly `routes/controller/service/repository` | `backend/modules/` |
| ORM / DB | Sequelize 6 (CLI reported ORM 6.37.8), PostgreSQL only, timestamps stored UTC | `backend/config/db.js:14-50` |
| Migrations | sequelize-cli; schema bootstrap + migrate under a DB advisory lock at start | `backend/cmd/start.sh`, `backend/migrations/` (3 live + ~150 archived) |
| Scheduler | `node-cron` inside the API process; 17 jobs; each tick wrapped in `pg_try_advisory_xact_lock` so only one process runs it | `backend/modules/tasks/taskScheduler.js:23-43,80-83`, `backend/services/jobLock.js:19-50` |
| Workers / queue | None separate. No Redis, no job queue. Webhook deliveries are a DB-backed retry table drained by a cron tick | `backend/modules/webhooks/dispatcher.js:13,224-246,271` |
| Notification channels | in-app, email, Telegram, Web Push, Apprise, plus webhook emit | `backend/models/notification.js:68-90,171-190,214-218` |
| Telegram | Per-user bot token, long-poll `getUpdates` every 5 s, leader-elected poller | `backend/modules/telegram/telegramPoller.js:11,212,551,615`, `telegramInitializer.js:23-26` |
| Frontend | React + TypeScript + webpack SPA, served as static files by the backend; PWA manifest | `frontend/`, `Dockerfile` (copies `dist` into `backend/dist`) |
| AI (optional) | OpenAI-compatible client, user- or env-configured base URL | `backend/modules/ai-assistant/service.js:4,106` |
| Deployment | Multi-stage `node:22-alpine` image, port 3002, `/api/health` healthcheck; compose file with `postgres:16-alpine`; Kubernetes doc | `Dockerfile`, `docker-compose.yml`, `docs/22-kubernetes.md` |

```mermaid
flowchart LR
  subgraph Clients
    PWA[React SPA / PWA]
    TG[Telegram user]
    EXT[API clients<br/>Bearer tt_ token]
    MCPc[MCP clients]
    CAL[CalDAV clients]
  end
  subgraph tududi["tududi process (Node 22, Express)"]
    API["REST /api and /api/v1"]
    AUTH[session+CSRF / API token / OIDC / OAuth]
    MOD[modules: tasks, inbox, notes, projects,<br/>areas, tags, people, habits, goals, views]
    CRON["node-cron scheduler<br/>(advisory-locked ticks)"]
    POLL[Telegram poller<br/>5 s getUpdates]
    NOTIF[Notification model<br/>fan-out]
    WH[Webhook dispatcher<br/>HMAC, 5 attempts]
    MCPs[MCP server]
  end
  PG[(PostgreSQL 16)]
  FS[(uploads / backups volumes)]
  PWA --> API
  EXT --> API
  MCPc --> MCPs --> MOD
  CAL --> API
  API --> AUTH --> MOD --> PG
  MOD --> FS
  TG -->|text message| POLL -->|InboxItem| PG
  CRON -->|reminder_at, due, defer, habits, summaries| NOTIF
  NOTIF --> PG
  NOTIF -->|Telegram / email / Web Push / Apprise| OUT[external channels]
  NOTIF --> WH -->|signed POST| HOOK[your endpoint]
```

Scheduler jobs (`backend/modules/tasks/taskScheduler.js:23-43`, all cron expressions in UTC):

| Job | Cron | Purpose |
|---|---|---|
| `task_reminders` | `* * * * *` | one-shot `reminder_at` notifications |
| `due_tasks` / `due_projects` | `*/15 * * * *` | due-soon and overdue notifications |
| `deferred_tasks` | `*/5 * * * *` | "defer until" has arrived |
| `habit_reminders` | `*/5 * * * *` | habit reminder time |
| `daily`, `weekdays`, `weekly`, `1h`…`12h` | 07:00 UTC or hourly multiples | Telegram task summaries per user frequency |
| `webhook_deliveries` / `webhook_summaries` | `* * * * *` / `*/5 * * * *` | drain webhook queue, daily summary webhooks |
| `cleanup_tokens`, `account_lifecycle` | nightly | housekeeping, hosted-mode trial lifecycle |

The scheduler is disabled when `NODE_ENV=test` or `DISABLE_SCHEDULER` is set (`taskScheduler.js:14-15`).

### 1.3 What I ran

Setup: `git archive` of `backend/`, `npm install --omit=dev --ignore-scripts`, PostgreSQL 16 from the host packages on a private port, `backend/cmd/start.sh` with `DISABLE_TELEGRAM=true SWAGGER_ENABLED=true`. Docker was not available, so the image and compose file were **not** exercised. All test processes and the database were removed afterwards.

| # | Test | Result |
|---|---|---|
| 1 | Boot on empty DB | Schema created, migrations reported up to date, admin user created from `TUDUDI_USER_EMAIL/PASSWORD`, `/api/health` returned `status: ok` |
| 2 | Login, then `POST /api/profile/api-keys` | Returned a `tt_…` token; all later calls used `Authorization: Bearer` on `/api/v1` with no CSRF token |
| 3 | `POST /api/v1/task` with `due_date` 2 days ago and `reminder_at` 1 minute ago | Created. At the next minute tick a `reminder` notification appeared and `reminder_sent_at` was set |
| 4 | Restart: created a task with `reminder_at` 40 s ahead, killed the process before it fired, kept it down past the reminder time, restarted | The missed reminder fired at the first tick after restart. The earlier reminder was **not** re-sent. No duplicates |
| 5 | Recurring: daily task due 2026-12-20, `PATCH status=2` | Task returned to `status 0` with `due_date` 2026-12-21 (one period from the *original* due date, so still overdue). `GET /task/:uid/recurring-history` showed one completion with `scheduled_for` and `completed_at` |
| 6 | `POST /task/:uid/skip-occurrence` | Due date advanced to 2026-12-22 without a completion |
| 7 | Overdue follow-up: invoked `checkDueTasks()` directly against the same DB | Unread overdue notification is destroyed and recreated each run; after marking it read, no new one; after ageing the read one past 2 days, a new overdue notification was created |
| 8 | Snooze: `PATCH defer_until` = +3 days on the overdue task | Rejected: "Defer until date cannot be after the due date." Accepted only when `due_date` was moved later in the same request |
| 9 | Memory: `POST /note`, then `GET /search?q=garage` | Note stored with no reminder; search returned it |
| 10 | People: `POST /people` | Person created with `relationship_type: other` |
| 11 | Swagger: `GET /api-docs/swagger.json` | OpenAPI 3.0.0 with 31 paths (far fewer than the routes that exist) |
| 12 | Memory footprint | Node process RSS ≈ 145–150 MB idle with a nearly empty DB (PostgreSQL not included) |

Not exercised live: Telegram, email, Web Push, Apprise, webhooks, MCP, CalDAV, attachments, sharing/groups, OIDC, backups, AI assistant, the Docker image.

### 1.4 Capability table

| Capability | Classification | Evidence / notes |
|---|---|---|
| REST API, versioned (`/api/v1`) | Implemented and verified | `backend/app.js:559-621`; tests 2–10 |
| API tokens (bearer, revocable, expiry field) | Implemented and verified | `backend/middleware/auth.js:71`, `backend/models/api_token.js`, `modules/users/routes.js:93-114`; test 2 |
| OpenAPI / Swagger | Partially implemented | Served only when `SWAGGER_ENABLED=true`, behind auth (`app.js:468-494`); spec covered 31 paths in my run |
| Session auth + CSRF, OIDC SSO, TOTP MFA | Implemented but not tested | Session login verified only as the path to create a token; OIDC/MFA code read (`modules/oidc/`, `modules/mfa/`) |
| Areas / projects / tasks / tags / views / goals | Implemented but not tested | Models `area.js`, `project.js`, `task.js`, `tag.js`, `view.js`, `goal.js`; only task create/update verified |
| Task statuses incl. `waiting`, `cancelled`, `planned` | Implemented but not tested | `backend/models/task.js:405-413` |
| Subtasks | Implemented but not tested | `parent_task_id` (`models/task.js:190-197`), `modules/tasks/operations/subtasks.js` |
| Task relations (`blocks`, `related_to`, `duplicates`) | Implemented but not tested | `backend/models/task_relation.js:4`; whether `blocks` gates completion is **unknown** |
| Recurrence: daily / weekly (multi-weekday) / monthly / monthly-weekday / last-day, interval, end date | Implemented and verified | `modules/tasks/recurringTaskService.js:38-97`; only daily verified live (test 5) |
| Completion-based recurrence | Implemented but not tested | `completion_based` (`models/task.js:145-149`); base date switches to "now" at `operations/recurring.js` `planOccurrenceAdvance` (~line 419) |
| Recurrence model: single task row advanced in place + completion log | Implemented and verified | `completeOccurrence` (`operations/recurring.js:471-490`), `RecurringCompletion` (`models/recurringCompletion.js`); test 5. `recurring_parent_id` still exists but generated children are legacy (`migrations/archive/20251204000002-migrate-recurring-instances.js`) |
| Skip an occurrence | Implemented and verified | `skipRecurringOccurrence` (`operations/recurring.js:495-560`); test 6 |
| One-shot task reminder (`reminder_at`) | Implemented and verified | `modules/tasks/taskReminderService.js:13-76`; tests 3–4 |
| Due-soon / overdue notifications | Implemented and verified | `modules/tasks/dueTaskService.js:11-197`; test 7 |
| "Remind me every day until done" as a configurable policy | Requires custom development | Only the fixed overdue behaviour exists (see 1.6) |
| Snooze / defer | Partially implemented | `defer_until` hides and later announces a task (`modules/tasks/deferredTaskService.js`), but cannot exceed the due date (`modules/tasks/utils/validation.js:156`); test 8. The overdue query ignores `defer_until` (`dueTaskService.js:17-30`) |
| In-app notifications (read / unread / dismiss) | Implemented and verified | `modules/notifications/routes.js:7-19`; test 7 |
| Telegram capture (message → inbox item) | Requires configuration | Per-user bot token; `createInboxItem` dedups on message id (`telegramPoller.js:271-300`); allowed-users list (`:306-340`). Not run |
| Telegram notifications and scheduled task summaries | Requires configuration | `telegramNotificationService.js`, `taskSummaryService.js:287`; batched overdue message (`dueTaskService.js:203-255`). Not run |
| Telegram commands beyond `/start`, `/help` (e.g. mark done from chat) | Not supported | `handleBotCommand` (`telegramPoller.js:347-375`) handles only those two; other text becomes an inbox item |
| WhatsApp | Not supported | No module; Apprise could relay outbound only (unverified) |
| Email / Web Push / Apprise channels | Requires configuration | `models/notification.js:171-190`, `modules/push/`, `modules/apprise/`. Not run |
| Outbound webhooks (task.created/updated/completed/deleted, task.overdue/due_soon/reminder/deferred_ready, daily_summary) | Implemented but not tested | `modules/webhooks/events.js:5-28`; HMAC-SHA256 signature header, 5 attempts with delays (`dispatcher.js:13,139-163,224-246`) |
| MCP server | Implemented but not tested | `modules/mcp/` with ~65 tool definitions across 13 tool files; `npm run mcp:start` |
| Inbox with rule-based NLP (dates, tags, projects) | Implemented but not tested | `compromise` + `chrono-node` (`modules/inbox/inboxProcessingService.js:6`, `nlpParsers.js:8`); no LLM involved |
| AI assistant | Requires configuration | OpenAI SDK with configurable base URL (`modules/ai-assistant/service.js`); test suite includes `ai-assistant-not-configured.test.js`. Core flows ran with no AI configured |
| Notes (markdown, tags, project link, public sharing, attachments) | Implemented and verified | Create + search verified (test 9); sharing/attachments code read only |
| Search | Implemented and verified | Substring `LIKE` over several entity types (`modules/search/service.js:110,392,500`); no full-text ranking or semantic search. A migration named `add-search-indexes` exists; index type not inspected |
| People | Implemented and verified | `models/person.js`; `relationship_type` ∈ family/work/friend/other (`modules/people/service.js:21`); tasks carry `assigned_to` and `involves` (`models/task.js:296-319`). Create verified (test 10) |
| Relationship history / interaction log per person | Not supported | No such model |
| Money, debts, ledgers, balances | Not supported | No amount/currency/payment fields outside `billing_*` models (subscription billing) |
| Attachments (tasks, notes, projects, inbox) | Implemented but not tested | `task_attachment.js`, `note_attachment.js`, `project_attachment.js`, `inbox_item_attachment.js`; uploads volume |
| Multi-user, roles, groups, sharing | Implemented but not tested | `role.js`, `permission.js`, `userGroup.js`, `groupShare.js`, `modules/shares/` |
| CalDAV server + remote calendar sync, ICS feeds | Implemented but not tested | `modules/caldav/`, `modules/calendar-feeds/` |
| Habits (streaks, targets) | Implemented but not tested | Habit columns on `tasks` (`models/task.js:207-290`), `modules/habits/` |
| Task audit trail | Implemented but not tested | `models/task_event.js`, `modules/tasks/taskEventService.js` |
| Backup / restore / export | Implemented but not tested | `modules/backup/`, `models/backup.js`, several `backup-*.test.js` |
| Plugin system | Not supported | No plugin loader; extension points are REST, webhooks, MCP |
| Docker self-hosting | Documented but not verified | `Dockerfile`, `docker-compose.yml` read; Docker unavailable here. Ran equivalently as plain Node |
| SQLite | Not supported | `dialect: 'postgres'` only (`config/db.js:31`); `config/legacySqlite.js` exists for upgrade detection |

### 1.5 Data model notes

- **Task** (`backend/models/task.js`) is a wide single table: scheduling (`due_date`, `due_has_time`, `start_date`, `defer_until`, `reminder_at`, `reminder_sent_at`), recurrence (6 columns + `completion_based`), hierarchy (`parent_task_id`, `recurring_parent_id`), placement (`project_id`, `area_id`, `goal_id`), people (`assigned_to`, `involves` as JSON text), ~18 `habit_*` columns, and `ai_insights` JSON. Habits are tasks with `habit_mode = true`.
- **Recurrence is "advance in place"**: completing a recurring task writes a `RecurringCompletion` row and moves `due_date` forward; the task never stays `done` unless the series ended (`operations/recurring.js:471-490`). Future occurrences shown in the UI are computed, not stored (`calculateVirtualOccurrences`, `recurringTaskService.js:324-435`). This is a clean pattern for "bill every month", and the completion log is the history.
- **Notification** rows carry `sources` (requested channels) and `channel_sent_at` (per-channel send timestamps), with `read_at` and `dismissed_at`. The overdue job uses these as its dedup state.
- **Reminder state is on the task** (`reminder_sent_at`), reset when `reminder_at` changes (`modules/tasks/core/builders.js:22,31`). One reminder per task; there is no reminders table.
- **Person** has `linked_user_id` (maps a contact to a workspace member) and a flat `relationship_type`.
- Both integer `id` and string `uid` exist on most entities; the API addresses by `uid`.

### 1.6 How "follow up until done" actually behaves

From `checkDueTasks` (`backend/modules/tasks/dueTaskService.js:11-197`), confirmed by test 7:

- Every 15 minutes, every open task with `due_date <= now + 24 h` is considered.
- If no `task_overdue` notification for that task exists in the last 2 days, one is created.
- If one exists and is **unread**, it is deleted and recreated (so it stays fresh in-app); Telegram is re-sent only if not sent in the last 24 h (`wasChannelRecentlySent('telegram', 24h)`, line 126).
- If one exists and is **read** or **dismissed**, nothing happens until it falls out of the 2-day window, then a new one is created.

Net effect: an overdue task nags about daily on Telegram while unread, roughly every 2 days once acknowledged, until the task is done/archived/cancelled. That is close to scenario A in spirit, but the cadence is hard-coded, it only starts at the due date, and the Telegram cadence is inferred from code (Telegram was not run).

Reminder delivery is **at-most-once**: `reminder_sent_at` is written *before* the notification is created (`taskReminderService.js:45-46`), so a crash or channel failure between the two loses that reminder rather than duplicating it.

### 1.7 License and reuse analysis

- MIT since 2025-07-20 (`git log -- LICENSE`: "Change project license to MIT (#185)"). `package.json` still says `"license": "ISC"`, a harmless inconsistency; the `LICENSE` file governs.
- **Reuse code:** permitted. Good candidates to lift: `recurringTaskService.js` (pure date functions, timezone-aware, heavily unit-tested), `services/jobLock.js` (advisory-lock job exclusivity), `modules/webhooks/dispatcher.js` (signed, retried deliveries), `modules/inbox/nlpParsers.js` (non-LLM capture parsing).
- **Fork:** legally fine, practically costly: one very fast maintainer, hosted-mode code throughout, and a database engine swap three months ago show the upstream moves in directions a fork would have to track or abandon.
- **Use as external service:** the most defensible option. API tokens + `/api/v1` + webhooks let our backend treat tududi as the task/inbox/notes store and react to `task.overdue` / `task.completed` events. Risk: API stability across upstream releases is unknown (no deprecation policy found; Swagger covers a fraction of routes).
- **Reuse ideas:** advance-in-place recurrence with a completion log; per-channel `channel_sent_at` dedup; notification `sources`; inbox-first capture from chat.

### 1.8 Maturity observations

- Tests: 337 backend `*.test.js` files (unit + integration, run against a real PostgreSQL service in CI, `.github/workflows/ci.yml:17-60`); ~179 frontend/e2e test files (Playwright e2e under `e2e/`). CI runs lint, DB bootstrap + migrations, backend tests.
- Leftover debug logging in a hot path: `console.log('[handleCompletionStatus]' …)` (`modules/tasks/operations/completion.js:10-28`).
- `tasks` table mixes tasks and habits; many nullable columns.
- Migrations are squashed into `migrations/archive/` with a bootstrap path; upgrade gates are tested (`db-prepare-upgrade-gate.test.js`).
- Security posture looks deliberate: rate limiters, CSRF, encrypted webhook secrets, SSRF guard on AI base URL (`modules/ai-assistant/baseUrlGuard.js`). Not audited.

### 1.9 Scenario assessment

| Scenario | Out of the box | Gap / custom work |
|---|---|---|
| **A** — "pay electricity bill tomorrow, remind me every day until I mark it paid" | **Partial.** Task with due date tomorrow; overdue notifications repeat until done (verified in-app; Telegram cadence from code). | "Every day" is not a setting; nagging starts only once due; acknowledged notifications slow to ~2 days. A real policy needs our own follow-up engine, e.g. driven by `task.overdue` webhooks or by polling the API. |
| **C** — loan S/500, partial repayments, balance from ledger, follow up until settled | **No.** No money model. | Entire obligation + transaction ledger is custom. tududi could hold a linked task and the person, nothing more. |
| **F/G** — permanent fact with no reminder, retrieved months later | **Yes** for storage (note, verified) and substring search (verified). | No semantic or ranked retrieval; natural-language recall would be custom or via the optional AI/MCP layer. |
| **I** — restart with no lost or duplicated reminders | **Yes for `reminder_at`** (verified: missed reminder delivered after restart, no duplicate). | At-most-once: a failure right after marking loses the reminder. Telegram update offsets are in memory (`telegramPoller.js:549-551`); capture dedup relies on message id. Multi-channel delivery after restart not tested. |
| **J** — works without any LLM | **Yes** (verified: no AI configured; capture NLP is rule-based). | — |
| **K** — snooze until Friday, then resume daily | **No as stated.** `defer_until` cannot pass the due date (verified); overdue job ignores it. | Workaround: move `due_date` to Friday; nagging resumes when overdue again. Proper snooze-then-resume needs custom follow-up state. |

### 1.10 Scores (0–5)

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 3 | Notes, tags, projects, attachments; search verified but substring-only. |
| Task & obligation management | 4 | Rich task model, recurrence with history, subtasks, relations; create/complete/recur verified. No obligation semantics. |
| Conditional follow-up engine | 2 | Overdue re-notification until done is real and verified, but fixed and not configurable; snooze constrained. |
| Financial obligations & partial payments | 0 | Nothing in the model. |
| People & relationships | 2 | Person entity with type and task links (create verified); no history or interaction log. |
| API & extensibility | 4 | `/api/v1` + bearer tokens verified; webhooks and MCP present but untested; Swagger incomplete; no plugins. |
| Linux/Docker deployment | 3 | Ran cleanly as plain Node + PostgreSQL; Dockerfile/compose read but not run. |
| Reliability & data integrity | 3 | DB-persisted reminder state and advisory-locked jobs; restart verified. At-most-once delivery, in-process cron, fast upstream churn. |
| Resource efficiency | 3 | ~145–150 MB RSS idle for Node (measured) plus a mandatory PostgreSQL. |
| License & reuse compatibility | 4 | MIT; held back by single-maintainer risk and interwoven hosted-mode code. |

### 1.11 Open questions

1. Does Telegram delivery behave as the code suggests (24 h re-send window, batching) with a real bot?
2. Do webhooks fire for scheduler-created notifications in self-hosted mode, and what does the payload contain? (`webhooksFeature` guard on create/update routes; plan default has `webhooks: false` for the hosted free tier.)
3. Is `/api/v1` treated as a stable contract? No versioning policy was found.
4. Does a `blocks` relation prevent completion or only display?
5. How does it behave with tens of thousands of notes under `LIKE` search?
6. What exactly do the hosted-mode guards do when `TUDUDI_HOSTED_MODE` is unset, across all modules (only spot-checked)?

---

## Part 2 — Super Productivity

### 2.1 Summary verdict

**Super Productivity is a client application, not a backend. It is not usable headless.** All domain logic (task state, recurring-instance creation, reminders, planner) runs inside the Angular app in a browser, Electron, or Capacitor WebView. The two server-side pieces in the repo do not change that:

- The **Docker image is nginx serving static files** (`Dockerfile:52`).
- **SuperSync** (`packages/super-sync-server`) is a Fastify + Prisma + PostgreSQL service that stores and relays an **operation log** (optionally with encrypted payloads). It has no scheduler that evaluates tasks or sends reminders, and cannot, by design, when payloads are encrypted.

The "local REST API" and MCP endpoint are an HTTP server in the Electron main process bound to `127.0.0.1:3876` that forwards each request over IPC to the renderer window (`electron/local-rest-api.ts:326,636,726`); it answers 503 when the renderer is not ready (`:517-521`). It is a desktop automation hook, not a server API.

**Recommended role: source of domain concepts only**, plus possibly an optional end-user client that some users already like. Its license (MIT) would allow lifting the pure recurrence utilities.

### 2.2 Architecture

| Layer | What it is | Evidence |
|---|---|---|
| App | Angular + NgRx; features under `src/app/features/` (tasks, task-repeat-cfg, reminder, planner, schedule, boards, note, project, tag, issue, focus-mode, …) | `src/app/features/` |
| Storage | IndexedDB database `SUP_OPS` holding an append-only operation log, snapshots, compaction, archive store | `src/app/op-log/persistence/db-keys.const.ts:11,26`, `indexed-db-op-log-adapter.ts`, `operation-log-compaction.service.ts` |
| Sync | Providers: WebDAV, Dropbox, OneDrive, local file, SuperSync; vector clocks and conflict handling in `packages/sync-core` | `packages/sync-providers/src/{webdav,dropbox,onedrive,local-file,super-sync}.ts` |
| SuperSync server | Fastify 5, Prisma 5.22, PostgreSQL; tables `users`, `passkeys`, `operations`, `user_sync_state`, `sync_devices`, `capture_*`, `invites`; WebSocket notifications; passkey / magic-link auth | `packages/super-sync-server/prisma/schema.prisma:13-308`, `src/sync/sync.routes.ts`, `src/api.ts` |
| Reminders (web/desktop) | Web Worker polling every 10 s over reminders posted from the app | `src/app/features/reminder/reminder.worker.ts:7,24-49`, `reminder.service.ts:78` |
| Reminders (mobile) | Native scheduled alarms via Capacitor LocalNotifications / Android AlarmManager, re-registered on boot | `src/app/core/platform/capacitor-reminder.service.ts`, `android/…/receiver/BootReceiver.kt` |
| Desktop shell | Electron (tray, idle detection, local file sync, local REST + MCP) | `electron/main.ts`, `electron/local-rest-api.ts`, `electron/mcp/` |
| Mobile | Capacitor Android and iOS projects | `capacitor.config.ts`, `android/`, `ios/` |
| Plugins | Sandboxed plugin API; bundled plugins include issue providers, automations, task-dependencies, importers, voice-reminder | `packages/plugin-api/src/types.ts:696-1052`, `packages/plugin-dev/` |
| Deployment | Static web app in nginx; optional WebDAV container; SuperSync compose (app + PostgreSQL + Caddy), Helm chart | `Dockerfile`, `docker-compose.yaml`, `packages/super-sync-server/docker-compose.yml`, `packages/super-sync-server/helm/` |

```mermaid
flowchart TB
  subgraph Device["Each device (browser / Electron / Capacitor)"]
    UI[Angular + NgRx app]
    RPT[task-repeat-cfg effects<br/>create instances on day change]
    REM[Reminder Web Worker 10 s<br/>or native alarms on mobile]
    OPLOG[(IndexedDB SUP_OPS<br/>operation log + snapshots)]
    PLG[Plugins / issue providers]
    UI --> RPT --> OPLOG
    UI --> REM
    UI --> OPLOG
    PLG --> UI
  end
  subgraph Desktop["Electron only"]
    LAPI["Local REST + MCP<br/>127.0.0.1:3876"]
  end
  LAPI -->|IPC to renderer| UI
  OPLOG <-->|ops, vector clocks| SYNC{Sync provider}
  SYNC --> WD[WebDAV / Dropbox / OneDrive / local file]
  SYNC --> SS["SuperSync server<br/>Fastify + Prisma"]
  SS --> PG[(PostgreSQL:<br/>operations, devices, capture items)]
  NGINX[nginx static image] -. serves app bundle .-> UI
```

### 2.3 Capability table

Nothing in this table was executed; "Implemented but not tested" means code was read.

| Capability | Classification | Evidence / notes |
|---|---|---|
| Recurring tasks (daily / weekly by weekday / monthly incl. Nth weekday and last day / yearly, every N, end date) | Implemented but not tested | `src/app/features/task-repeat-cfg/task-repeat-cfg.model.ts:15-114`; many `store/*.util.ts` with specs |
| Instance creation | Implemented but not tested | A separate `TaskRepeatCfg` entity; real task instances are created client-side when the local date changes after initial sync (`src/app/features/tasks/store/task-due.effects.ts:55-88`) via `_getActionsForTaskRepeatCfg` (`task-repeat-cfg.service.ts:287-440`). The code itself notes a known gap: the effect only fires on date change (`task-due.effects.ts:58`) |
| Idempotent instances across devices | Implemented but not tested | Deterministic id `rpt_<cfgId>_<YYYY-MM-DD>` (`get-repeatable-task-id.util.ts:22-35`) |
| Uncompleted instance handling | Implemented but not tested | By default the old instance stays open (overdue) and a new one is created; `waitForCompletion` blocks the next until the current is done (`task-repeat-cfg.service.ts:375-388`); `skipOverdue` drops missed ones (`:390-404`); `repeatFromCompletionDate` re-anchors on completion (`store/task-repeat-cfg.effects.ts:715-762`) |
| Pause a series, with auto-resume day | Implemented but not tested | `isPaused`, `resumeOnDay` (`task-repeat-cfg.model.ts:57-62`) |
| Reminders | Implemented but not tested | Client only: Web Worker (`reminder.worker.ts`), native alarms on mobile. Reminder options are offsets from the scheduled time (`task.model.ts:33-45`) |
| Server-side scheduler / reminders with app closed (desktop/web) | Not supported | No scheduler in `packages/super-sync-server/src`; server stores ops only |
| Snooze | Implemented but not tested | Sets a new `remindAt = now + N minutes` from the reminder dialog (`dialog-view-task-reminders.component.ts:341-343`); a "repeat daily until done" reminder policy was not found |
| Task completion, "won't do" | Implemented but not tested | `isDone`, `doneOn`, `wontDoOn` (`task.model.ts:158-170`) |
| Subtasks | Implemented but not tested | `parentId`, display-only third level `nestedUnderId` (`task.model.ts:171-179`) |
| Task dependencies | Requires a plugin | `packages/plugin-dev/task-dependencies/` (behaviour not inspected) |
| Scheduling: due day / due time / deadline / planner / schedule / boards | Implemented but not tested | `dueDay`, `dueWithTime`, `deadlineDay`, `deadlineWithTime`, `deadlineRemindAt` (`task.model.ts:117-152`); `features/planner`, `features/schedule`, `features/boards` |
| Offline operation | Implemented but not tested | Local-first by construction: all state in IndexedDB op-log |
| Sync: WebDAV, Dropbox, OneDrive, local file | Requires configuration | `packages/sync-providers/src/` |
| Sync: self-hosted SuperSync server | Requires configuration | In-repo server with Dockerfile, compose, Helm; stores `operations` rows with `payload` JSON, `vectorClock`, `isPayloadEncrypted` (`schema.prisma:89-118`) |
| End-to-end encrypted sync | Implemented but not tested | `src/app/op-log/encryption/`, `isPayloadEncrypted` flag |
| Import / export (JSON backup, privacy export, importers for Todoist / TickTick / MS To Do) | Implemented but not tested | `src/app/imex/file-imex/`, `src/app/op-log/backup/`, `packages/plugin-dev/{todoist,ticktick,ms-todo}-import` |
| Local REST API (tasks, projects, tags, notes, repeat cfgs, time tracking control) | Requires configuration | Electron desktop only, loopback, token in a 0600 file, opt-in (`electron/local-rest-api.ts:57-110`; routes in `src/app/features/tasks/local-rest-api-task-routes.service.ts:430-1065`, `…/note/local-rest-api-note-routes.service.ts`, `…/task-repeat-cfg/local-rest-api-task-repeat-cfg-routes.service.ts`) |
| MCP endpoint (list/get/create task, set current task, …) | Requires configuration | `electron/mcp/mcp-tools.ts:66-611`; desktop only |
| Server-side task capture for agents | Partially implemented | SuperSync `capture` routes accept sealed (public-key encrypted) items that a device later claims and turns into tasks (`schema.prisma:175-236`, `src/capture/capture.routes.ts:188-211`). Write-only inbox; the server cannot read or act on tasks |
| Headless / server use of the domain logic | Not supported | Logic lives in Angular services and NgRx effects; REST needs a live renderer window |
| Plugin API | Implemented but not tested | Hooks, UI registration, task/project/tag CRUD, synced storage, HTTP requests, issue-provider registration (`packages/plugin-api/src/types.ts:696-1052`) |
| Issue-provider integrations | Requires a plugin | Bundled plugins: GitHub, GitLab, Gitea, Linear, ClickUp, Trello, Redmine, OpenProject, Azure DevOps, Nextcloud Deck, CalDAV; built-in Jira and calendar (`src/app/features/issue/providers/`, `packages/plugin-dev/*-issue-provider`) |
| Automations (trigger → action rules) | Requires a plugin | `packages/plugin-dev/automations/` (rule set not inspected) |
| Mobile apps | Implemented but not tested | Capacitor Android + iOS projects, native alarm handling, CI workflows for both |
| Notes | Implemented but not tested | Project-scoped notes (`src/app/features/note/`); no knowledge-base features found |
| People / contacts | Not supported | No such entity |
| Money / debts | Not supported | No such entity (an `invoicing` plugin exists for time-tracking invoices; not inspected) |
| Telegram / WhatsApp | Not supported | None found |
| Multi-user / sharing | Not supported | Single-user data model; SuperSync has accounts only to separate users' logs |

### 2.4 Data model notes

- **Task** (`src/app/features/tasks/task.model.ts`): `projectId`, `tagIds`, `parentId`, time tracking (`timeSpentOnDay`, `timeEstimate`), scheduling with a deliberate mutual-exclusivity rule between `dueDay` (date) and `dueWithTime` (instant) (`:117-136`), separate **deadline** fields distinct from the planned date (`:143-152`), `remindAt`, `repeatCfgId`, issue-link fields, attachments.
- **TaskRepeatCfg** is a template + schedule + creation cursor (`lastTaskCreationDay`) + exception list (`deletedInstanceDates`), with per-series behaviours (`waitForCompletion`, `skipOverdue`, `repeatFromCompletionDate`, `isPaused`/`resumeOnDay`, `deadlineOffsetDays`, subtask templates).
- **Operation log**: every state change is an operation with entity type/id, vector clock, schema version, client timestamp; snapshots and compaction keep it bounded; the server assigns a per-user `serverSeq` (`schema.prisma:89-118`).

### 2.5 Concepts worth borrowing

1. **Deterministic occurrence IDs** (`<series>_<local-date>`) so that generating an occurrence is idempotent across restarts, retries and devices. Directly relevant to scenario I.
2. **Series behaviours as explicit flags**: `waitForCompletion` (no pile-up), `skipOverdue`, `repeatFromCompletionDate`, pause with `resumeOnDay` (a clean model for "snooze the whole series until Friday").
3. **Creation cursor + exception list** (`lastTaskCreationDay`, `deletedInstanceDates`) instead of pre-materialising future instances.
4. **Planned date vs deadline** as separate fields, each with its own reminder (`remindAt`, `deadlineRemindAt`).
5. **Date-only vs instant** kept mutually exclusive (`dueDay` vs `dueWithTime`), avoiding timezone ambiguity for all-day items. tududi solves the same problem with `due_has_time`.
6. **Reminder dedup keyed on the occurrence** (`taskId + remindAt`), so a reschedule yields a fresh, unsuppressed reminder (`reminder.service.ts:66-68,147-148`).
7. **Operation log with vector clocks** as an audit and sync substrate, if offline-capable clients are ever in scope.
8. **Sealed capture inbox**: a server endpoint that accepts items it cannot read, for later claim by a trusted device.
9. **Re-registering native alarms on boot/app update** for any future mobile client (`BootReceiver.kt`).

### 2.6 License and reuse analysis

- Root `LICENSE` is MIT (© 2018 Johannes Millan; last touched 2019). `packages/plugin-api/package.json` declares MIT. `packages/super-sync-server/package.json` has no `license` field and no separate LICENSE file, so it falls under the root MIT license; its `legal/` directory holds terms of service for the hosted offering, which are not a software license. `NOTICE` lists third-party docs/tooling material only.
- **Reuse code:** the recurrence utilities under `src/app/features/task-repeat-cfg/store/*.util.ts` are pure TypeScript with specs and could be lifted. Everything else is bound to Angular/NgRx.
- **Fork:** pointless for a backend; it would be forking a UI.
- **External service:** not possible; there is no server that understands tasks. SuperSync could in theory be fed operations by a custom client, but that means re-implementing the client's reducers and (with encryption on) holding the user's key.
- **Reuse ideas:** yes, see 2.5.

### 2.7 Maturity observations

- Very mature and very active: 23,567 commits since 2016; 1,441 in the last 90 days; one dominant maintainer (4,791 + 150 commits in the last year) with a longer contributor tail than tududi.
- Tests: 1,170 `*.spec.ts` under `src/`, 547 e2e specs, 112 test files for the sync server; ~40 CI workflows covering web, Electron, Android, iOS, plugins, SuperSync, CodeQL.
- Code comments are unusually candid about edge cases and known gaps (e.g. `task-due.effects.ts:58`), which helps when borrowing logic.

### 2.8 Scenario assessment

| Scenario | Out of the box | Gap / custom work |
|---|---|---|
| **A** — remind daily until paid | **Partial, client-only.** A daily repeat with `waitForCompletion`, or a single task that stays overdue, keeps the item visible; a reminder fires at its time on a running client or via native mobile alarm. | No repeating nag policy found; nothing fires on web/desktop while the app is closed; no server to deliver via Telegram/WhatsApp. |
| **C** — loan with partial repayments | **No.** | Entirely custom. |
| **F/G** — permanent fact, no reminder | **Weak.** Project notes exist and sync. | Not a knowledge store; retrieval is in-app only. |
| **I** — server restart, no lost/duplicated reminders | **Not applicable.** There is no server-side reminder. | The deterministic-ID idea is the transferable part. Client restart behaviour not tested. |
| **J** — works without an LLM | **Yes** by construction (AI appears only in optional plugins). Not run. | — |
| **K** — snooze until Friday then resume daily | **Partial.** Per-reminder snooze by minutes; a repeat series can be paused with `resumeOnDay`. | Client-only; not a follow-up policy. |

### 2.9 Scores (0–5)

Scored as a foundation for our server-side platform, not as an end-user app. Nothing was executed, so no dimension scores high on behaviour.

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 1 | Project notes only, in a client store. |
| Task & obligation management | 3 | Excellent task and recurrence model (code read), but it lives in a UI client. |
| Conditional follow-up engine | 1 | Client-side reminders and series flags; no server, no until-done policy. |
| Financial obligations & partial payments | 0 | Nothing in the model. |
| People & relationships | 0 | No entity. |
| API & extensibility | 2 | Rich plugin API; REST/MCP are loopback-only and need a running Electron window. |
| Linux/Docker deployment | 2 | Static nginx image and a SuperSync compose exist (not run); neither hosts domain logic. |
| Reliability & data integrity | 3 | Op-log, vector clocks, heavy test coverage (code read); irrelevant to server-side reminders. |
| Resource efficiency | 3 | Static hosting is trivial; SuperSync adds Node + PostgreSQL. Not measured. |
| License & reuse compatibility | 5 | MIT throughout; pure recurrence utilities are liftable. |

### 2.10 Open questions

1. How do reminders behave on a browser tab that was closed at the reminder time (fires late on next open, presumably; not tested)?
2. What exactly do the `automations` and `task-dependencies` plugins support?
3. Would the author accept a headless mode? No sign of one in the code.
4. Is the SuperSync wire protocol documented and stable enough for a third-party client? (`packages/super-sync-server/docs/` not reviewed in depth.)

---

## Part 3 — Cross-cutting conclusions for this workstream

**Facts**

- tududi is a server with a working REST API, tokens, DB-backed reminder state and restart-safe one-shot reminders (verified). Super Productivity has no server-side domain logic (code read).
- Neither project models money, debts, partial payments, or a configurable follow-up policy.
- Both are MIT.

**Assumptions (not verified)**

- tududi's Telegram, webhook and MCP paths work as their code reads.
- tududi's hosted-mode guards are inert in self-hosted mode everywhere, not only where spot-checked.

**Recommendations**

- Neither should be the source of truth for obligations or the follow-up engine; those need custom development regardless.
- If a ready-made task/inbox/notes layer is wanted, tududi can be run **as an external service** behind our backend, integrated through `/api/v1` and webhooks. Treat it as replaceable, pin a version, and expect upstream churn.
- Do not fork either.
- Borrow: tududi's advance-in-place recurrence with completion log, advisory-lock job exclusivity, and signed webhook delivery queue; Super Productivity's deterministic occurrence IDs, series flags (`waitForCompletion`, `skipOverdue`, pause-until), and the planned-date vs deadline split.

**Rejected alternatives**

- Super Productivity as headless backend: rejected, the REST API is a proxy into a desktop renderer.
- SuperSync as our sync/storage server: rejected, it stores opaque client operations and offers no query or scheduling.
- Forking tududi to add a ledger: rejected for now, because the maintenance cost of tracking a single fast-moving maintainer outweighs the head start.

**Technical risks**

- tududi upstream instability (engine swap, SaaS features) breaking an integration.
- tududi reminder delivery is at-most-once; a platform promising "never lose a reminder" must add its own delivery ledger.
- Mandatory PostgreSQL raises the home-server baseline compared with an SQLite design.
