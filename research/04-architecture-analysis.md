# Deliverable 4 — Source-code architecture analysis

This file summarises the architecture of each serious candidate and what to take from it. The full analyses, with a diagram, capability table and file references for all twenty repositories, are in the notebooks:

| Notebook | Repositories |
|---|---|
| `notebook/01-openjarvis-openultron.md` | OpenJarvis, OpenUltron |
| `notebook/02-nod-n8n.md` | Nod, n8n |
| `notebook/03-vikunja-donetick.md` | Vikunja, Donetick |
| `notebook/04-superproductivity-tududi.md` | Super Productivity, tududi |
| `notebook/05-monica-kindred.md` | Monica, Kindred |
| `notebook/06-memos-khoj-letta.md` | Memos, Khoj, Letta |
| `notebook/07-knowledge-apps.md` | AFFiNE, AppFlowy, SiYuan, Logseq |
| `notebook/08-pms-dotstell-offpim.md` | Personal Management System, Dotstell, offPIM |

File references below are relative to each repository's root at the commit listed in `data/git-stats.tsv`.

## Vikunja

```mermaid
flowchart TB
    Client[Web UI, CalDAV clients, API clients] --> API[REST API v1 and v2<br/>scoped API tokens]
    API --> Models[pkg/models<br/>tasks, reminders, relations, webhooks]
    Models --> DB[(SQLite, PostgreSQL or MySQL)]
    Models --> Bus[In-memory event bus]
    Cron[In-process cron] --> Models
    Bus --> Listeners[Listeners: email, webhooks]
    Listeners --> Out[Email, signed webhooks]
```

- **Single Go binary** with an in-process cron and an in-memory event bus. Redis is optional. About 111 MB resident memory when idle (measured).
- **Recurring completion:** `updateDone` in `pkg/models/tasks.go:2315-2344` reopens the same row with shifted dates and overwrites `done_at`.
- **Reminders:** bare timestamps without delivery state, `pkg/models/task_reminder.go:50-60,155-160`.
- **Overdue notifications:** `pkg/models/task_overdue_reminder.go:176-236` emits overdue events at the user's configured time. This is the only repeat-until-done mechanism.
- **Webhooks:** 26 events registered in `pkg/models/listeners.go:58-87`, signed with HMAC.
- **Weakness for our purpose:** events and cron ticks live in memory, so anything due during downtime is lost. Observed in a 95-second outage.
- **Licence gating:** `pkg/license/license.go:66-78` disables time tracking, the admin panel, audit logs and invites without a key.

## Donetick

```mermaid
flowchart TB
    Client[Web and mobile UI, API clients] --> API[REST API]
    API --> Chore[internal/chore<br/>recurrence, history]
    Chore --> DB[(SQLite or PostgreSQL)]
    Chore --> Planner[Notification planner]
    Planner --> Outbox[(Notification rows with sent flag)]
    Loop[Polling scheduler] --> Outbox
    Loop --> Channels[Telegram, Pushover, Discord, webhook]
```

- **The outbox is the part worth copying:** `internal/notifier/model/model.go:8-20` and `internal/notifier/scheduler.go:183-221`. Reminders are rows, so a reminder due during downtime was delivered once on restart (observed).
- **History:** every completion, skip or reschedule writes a row with a note, `internal/chore/repo/repository.go:1044`.
- **Defects observed or read:** snooze and skip do not re-plan reminders (`handler.go:2211-2325`); the overdue-nagging query has no caller (`repo/repository.go:1372`); failed sends are marked sent (`scheduler.go:206-221`); six reminder offsets corrupt the record.

## tududi

```mermaid
flowchart TB
    Client[Web UI, Telegram bot, MCP clients] --> API[Express REST /api/v1<br/>bearer API tokens]
    API --> Modules[Modules: tasks, notes, projects, inbox, webhooks]
    Modules --> DB[(PostgreSQL)]
    Cron[node-cron, advisory-locked ticks] --> Modules
    Modules --> Out[Telegram, signed webhooks]
```

- **Scheduler:** in-process cron with database advisory locks, `backend/modules/tasks/taskScheduler.js:23-43,82` and `backend/services/jobLock.js`.
- **Recurrence:** advances in place with a completion log, `modules/tasks/operations/recurring.js:471-490`.
- **Overdue re-notification:** `modules/tasks/dueTaskService.js:11-197`, with a hard-coded cadence.
- **Constraint:** `defer_until` cannot be later than the due date, `modules/tasks/utils/validation.js:156`.
- **Risk:** one effective maintainer, hosted-service billing code interleaved, 417 commits in 90 days.

## Nod

```mermaid
flowchart TB
    Owner[Owner via web UI, Telegram, WhatsApp] --> Srv[Fastify server<br/>single owner]
    Srv --> PG[(PostgreSQL)]
    Srv --> Boss[pg-boss queue]
    Sched[schedules.ts] --> Boss
    Boss --> Turn[LLM agent turn]
    Turn --> Tools[Tools: browser and workspace containers, integrations]
    Turn --> Mem[Memory: one Markdown document]
```

- **Scheduler quality is high:** enqueue and row update in one transaction, revision fencing, restart re-enqueue, coalesced misfires with a skip log, per-schedule time zone (`src/server/schedules.ts:431-462, 634-641, 393-422, 825-848`).
- **But its only action is an LLM turn** (`schedules.ts:496-506`), so an outage stops everything.
- **Memory** is one Markdown blob capped at 256 KB (`src/server/memory-tree.ts:16`).
- **Take the patterns, not the code.**

## n8n

```mermaid
flowchart TB
    Triggers[Schedule, webhook and app triggers] --> Engine[Workflow engine]
    Engine --> DB[(SQLite or PostgreSQL<br/>workflows, executions, scheduled tasks)]
    Engine --> Queue[Optional Redis queue and workers]
    Engine --> Nodes[Integration nodes<br/>Telegram, WhatsApp Cloud API, email, HTTP]
    Wait[Wait tracker, 60 s poll] --> DB
    API[Public REST API] --> DB
```

- **Durable scheduling:** tasks claimed with `FOR UPDATE SKIP LOCKED`, `packages/@n8n/db/src/repositories/scheduled-task.repository.ts:414-418`.
- **Missed runs are skipped by default;** coalescing is opt-in per node (`ScheduleTrigger.node.ts:447-466`).
- **State for "until paid" has to live somewhere else.** A workflow would poll our backend or keep its own data, which makes n8n a second owner of business rules.
- **No run-workflow endpoint** in the public API; integration is through webhooks.

## OpenJarvis

```mermaid
flowchart TB
    Ch[Channels: Telegram, WhatsApp, others] --> Srv[FastAPI server<br/>one shared bearer key]
    Ext[External apps] --> OAI["/v1/chat/completions"]
    OAI --> Agents
    Srv --> Agents[Agents and tool registry]
    Agents --> LLM[Model providers, local or hosted]
    Agents --> MCPc[MCP client: stdio, HTTP]
    Agents --> Mem[Memory: JSONL facts, FTS5 documents]
    TS[TaskScheduler, SQLite, off by default] --> Agents
    AS[AgentScheduler, in-memory] --> Agents
```

- **Two unconnected schedulers.** The persistent one is off by default and not started by the server (`core/config.py:1572`, `cli/scheduler_cmd.py:313`). The other keeps fire times in memory (`agents/scheduler.py:69-109`).
- **Memory:** facts in a JSONL file capped at 1,000 with oldest-first eviction (`src/openjarvis/memory/store.py:339-346`).
- **Integration path for us:** it is an MCP client, so our backend can expose tools to it. There is no tool-execution endpoint and no REST for schedules.
- **Deployment caveat:** the compose file gives the main service no data volume.

## Monica 6.0 preview

```mermaid
flowchart TB
    UI[Web UI] --> App[Laravel application]
    Ext[API clients, MCP clients] --> API["/api/v1 — Sanctum keys, OAuth"]
    API --> App
    App --> DB[(Database)]
    Sweep[Scheduler: every 5 minutes] --> Rules[Reminder rules]
    Rules --> Occ[Occurrences]
    Occ --> Notif[Notifications: in-app, email]
```

- **Reminder pipeline** in `routes/console.php:51-57` and `app/Jobs/DeliverDueNotifications.php`: rule → occurrence → notification, with an idempotent generation key and a frozen time zone.
- **Cadence** is once, weekly, monthly or yearly (`app/Enums/ReminderCadenceEnum.php:17-20`); no daily option and no stop condition.
- **No money model** in this line.

## Personal Management System

```mermaid
flowchart TB
    SPA[Vue 3 front end, separate repository] --> API[Symfony JSON API, JWT]
    API --> Ent[Doctrine entities per module]
    Ent --> DB[(MariaDB)]
    Cron[System cron in container] --> Cmd[Console commands]
    Cmd --> Discord[Discord webhook]
```

- **Money owed:** `src/Entity/Modules/Payments/MyPaymentsOwed.php:18-37`, a flat row. The write path truncates the amount to an integer (`src/Action/Modules/Payments/MyPaymentsOwedAction.php:123`).
- **Issues** (`src/Entity/Modules/Issues/`) hold dated contact attempts and progress entries. This is the best existing shape for the provider-invoice scenario.
- **No tests, no CI, one maintainer.**

## Memos

```mermaid
flowchart TB
    UI[Web UI] --> API[RPC and REST gateway, OpenAPI]
    MCP[MCP clients] --> MCPS[In-repo MCP server]
    MCPS --> API
    API --> Store[Store layer]
    Store --> DB[(SQLite, PostgreSQL or MySQL)]
    Store --> Hooks[Webhook queue, in memory]
```

- **Clean, small and well maintained**, with no scheduler (`server/server.go:170-183`) and no revision history.
- **Pattern to borrow:** an MCP server generated from an OpenAPI allowlist (`server/mcp/catalog.go:13-53`).

## What each project contributes to our design

| Source | Pattern adopted in `05-domain-model.md` |
|---|---|
| Donetick | Notifications as persisted outbox rows with delivery state |
| Nod | Enqueue-next in the same transaction; revision fencing; coalesced misfires with a skip record |
| n8n | `SKIP LOCKED` claiming; `(job, scheduledFor)` dedup key |
| Monica 6.0 | Policy → attempt → notification; frozen time zone; directed relationship roles; contact resolution endpoint |
| Super Productivity | Deterministic occurrence IDs; pause with a resume day; planned date separate from deadline |
| PMS | A pending case with dated contact attempts and attachments |
| Memos | MCP tools generated from the OpenAPI description |
| Vikunja | Scoped API tokens; signed webhooks; merge-patch updates to avoid field loss |
| OpenUltron | Prepare-then-confirm for risky actions; refuse to store secrets in memory |
| Kindred, PMS, Monica | Counter-examples for the money model |
