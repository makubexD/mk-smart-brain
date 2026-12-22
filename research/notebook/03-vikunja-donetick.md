# 03 — Vikunja and Donetick (task layer and follow-up candidates)

Workstream notebook. Read-only due diligence, 2026-12-22.

| | Vikunja | Donetick |
|---|---|---|
| Repo | go-vikunja/vikunja | donetick/donetick |
| Clone inspected | `2fc3bd29e` (`v2.9.1-5-g2fc3bd29e`, 2026-12-22) | `e466459` (`v0.1.92-beta.2-4-ge466459`, 2026-12-21) |
| What was run | Official release binary `v2.9.1` (linux-amd64, sha256 verified), SQLite | `go build` of the clone HEAD (CGO off, Go 1.27.5), SQLite |
| License | AGPL-3.0-or-later (`LICENSE`, file headers, `frontend/package.json:6`); `desktop/` is GPL-3.0-or-later | AGPL-3.0 text (`LICENSE.md`); "or later" not stated in the files I read — unknown |

Conventions: every capability carries exactly one classification. "Verified" means I ran it in this session; "code read" means I read the implementation and did not exercise it. Paths are relative to each repo root.

Limits of this pass:
- Docker was not available, so no container image was built or run. Both apps were run as plain processes.
- No mail server, Telegram, Pushover, Discord or FCM endpoint was reachable. Only webhook delivery to a local receiver was exercised.
- Vikunja was tested at the `v2.9.1` release binary; code references are to the clone five commits later.
- The Donetick binary has no usable web UI: `frontend/dist` in the repo contains only a placeholder `index.html`. Only the API was tested.

---

## Part 1 — Vikunja

### 1.1 Verdict

Vikunja is a mature, API-first task manager that can serve as the general task layer as an external service. It cannot be the source of truth for financial obligations: there is no amount, currency, counterparty, ledger or custom-field concept anywhere in the task model.

Answer to the key question: the recurring mechanism (`repeat_after` / `repeat_mode`) is the wrong tool for one outstanding obligation. Marking a repeating task done rolls the same row forward and reopens it, so "done" never sticks, `done_at` is overwritten, and no completion history is kept. Reminders are one-shot timestamps and never repeat.

The usable primitive for "nag until done" is different: a plain non-repeating task with a due date, plus the `task.overdue` webhook event, which fires once per day at the user's configured time while the task is undone. That gives a daily tick with no duplicates and a preserved "still outstanding" state. It is stateless, though: a tick that falls in a downtime window is lost (verified), there is no per-task cadence, and no snooze.

### 1.2 Architecture

```mermaid
flowchart LR
  subgraph Clients
    FE[Vue frontend - embedded in binary]
    EXT[API clients / bots]
    DAV[CalDAV clients]
  end
  subgraph Vikunja[Single Go binary]
    R[Echo router<br/>/api/v1 + /api/v2 Huma]
    M[pkg/models<br/>CRUD + permissions]
    EV[Watermill event bus<br/>in-memory GoChannel]
    CR[robfig/cron<br/>in-process]
    N[notifications<br/>DB + mail + websocket]
    WH[Webhook delivery listener<br/>HMAC, retries]
    CD[CalDAV /dav]
    MCP[MCP /api/v2/mcp]
  end
  DB[(SQLite / Postgres / MySQL<br/>xorm + xormigrate)]
  FS[(files: local or S3)]
  KV[(keyvalue: memory or Redis - optional)]
  FE --> R
  EXT --> R
  DAV --> CD
  R --> M --> DB
  M --> EV
  CR --> M
  CR --> EV
  EV --> WH --> OUT[HTTP webhook targets]
  EV --> N --> MAIL[SMTP]
  M --> FS
  R --> KV
```

- **Layers.** Echo v5 HTTP router, models with a generic CRUD/permission interface, xorm ORM (`go.mod:65,102`). API v2 is built on Huma (`go.mod:41`, `pkg/routes/api/v2/huma.go:135-138`).
- **Database.** SQLite, Postgres, MySQL (`pkg/db/db.go:98-113`). 209 migration files in `pkg/migration`, applied at startup; `migrate list|rollback` commands (`pkg/cmd/migrate.go:37-58`).
- **Scheduler.** `robfig/cron/v3`, in-process, no persistence (`pkg/cron/cron.go:28-37`). Minute-level jobs for reminders, overdue digests and saved filters; hourly housekeeping jobs.
- **Event bus.** Watermill with the in-memory `gochannel` pub/sub (`pkg/events/events.go:37-40,104-109`), retry middleware and a poison queue (`pkg/events/events.go:160-161,212-213`). Events not yet handled are lost on process exit.
- **Redis.** Optional, only as a key-value/rate-limit backend (`pkg/modules/keyvalue/`, `config-raw.json:279-294,780-786`). Not needed for the tests below.
- **Deployment.** One static binary with the frontend embedded; `Dockerfile:40-61` is a `FROM scratch` image, port 3456, UID 1000, SQLite at `/db/vikunja.db`. systemd and OpenRC units ship in the repo root.

### 1.3 Capability table

| Capability | Classification | Evidence |
|---|---|---|
| Task model: title, description, done/done_at, due/start/end dates, priority, percent_done, color, assignees, labels, index/identifier, soft delete | Implemented and verified | `pkg/models/tasks.go:93-204` (`Task`); created and read tasks over REST |
| Recurrence: fixed interval in seconds (`repeat_after`) | Implemented and verified | `pkg/models/tasks.go:112`, `setTaskDatesDefault` `:2151-2186`; run 1.5-A |
| Recurrence: monthly (`repeat_mode=1`) | Implemented and verified | `setTaskDatesMonthRepeat` `:2188-2215`, `addOneMonthToDate` `:2111-2118`; run 1.5-B (day-of-month drifts after a short month) |
| Recurrence: from completion date (`repeat_mode=2`) | Implemented but not tested | `setTaskDatesFromCurrentDateRepeat` `:2217-2276` |
| Recurrence by weekday, nth weekday, end date, count | Not supported | `TaskRepeatMode` has three values only, `pkg/models/tasks.go:49-54` |
| Completion of a repeating task: same row reopened, dates advanced | Implemented and verified | `updateDone` `:2315-2344`; run 1.5-A |
| Completion history for repeating tasks | Not supported | `done_at` is a single column, overwritten (`:2334`); no history table in the 45-table schema (run 1.5-A) |
| Reminders: absolute timestamp | Implemented and verified | `TaskReminder` `pkg/models/task_reminder.go:50-60`; run 1.5-C |
| Reminders: relative to due/start/end date | Implemented and verified | `ReminderRelation` `:37-44`, `updateRelativeReminderDates` `tasks.go:2346`; run 1.5-C |
| Repeating reminders for one undone task | Not supported | A reminder is one timestamp; the cron matches only the current minute (`task_reminder.go:155-160,246-247`) |
| Daily overdue notification while undone | Implemented and verified | `RegisterOverdueReminderCron` `pkg/models/task_overdue_reminder.go:176-236`; run 1.5-D observed one firing; the daily repetition is from code reading |
| Reminder delivery: webhook event `task.reminder.fired` | Implemented and verified | `sendDueReminders` `task_reminder.go:266-285`; run 1.5-C |
| Reminder delivery: in-app notification (DB) | Implemented and verified | `notifications.Notify` `pkg/notifications/notification.go:134`; `GET /notifications` returned 3 rows |
| Reminder delivery: email | Requires configuration | Needs `mailer.enabled` and per-user `email_reminders_enabled` (`task_reminder.go:296-298`); not tested |
| Reminder delivery: websocket push to open clients | Implemented but not tested | `notification.created.websocket.notification.push` listener in startup log; `pkg/websocket/` |
| Native mobile/web push, Telegram, ntfy, Gotify | Not supported | No such code under `pkg/` (case-insensitive grep for webpush/ntfy/gotify/telegram returned nothing) |
| Catch-up of reminders missed during downtime | Not supported | No "sent" marker on `task_reminders`; run 1.5-E lost both a reminder and an overdue tick |
| Snooze | Requires custom development | No snooze field; a client must rewrite the reminder or due date |
| Labels | Implemented and verified | `pkg/models/label.go:30`; run 1.5-F |
| Projects, sub-projects, views, kanban buckets | Implemented but not tested | `pkg/models/project.go`, `project_view.go`, `kanban.go`; only the default Inbox was used |
| Saved filters | Implemented and verified | `pkg/models/saved_filters.go:34`; run 1.5-F |
| Filter query language (`&&`, `||`, parentheses, `=,!=,<,>,<=,>=,like,in,not in`, date math such as `now+7d`) | Implemented and verified | `pkg/models/task_collection_filter.go:38-48,319`; run 1.5-F |
| Text search (`s=`) | Implemented and verified | `pkg/models/task_search.go`; run 1.5-F |
| Task relations: subtask, parenttask, related, duplicateof, duplicates, blocking, blocked, precedes, follows, copiedfrom, copiedto | Implemented and verified | `pkg/models/task_relation.go:38-49`; `blocking` created, unknown kind rejected with code 4007 |
| Comments | Implemented and verified | `pkg/models/task_comments.go:32`; run 1.5-F |
| Attachments | Implemented and verified | `pkg/models/task_attachment.go:53`; multipart upload returned an attachment id |
| Custom fields / arbitrary metadata on tasks | Not supported | No such column in `Task`; unknown JSON keys (`amount`, `currency`, `metadata`) were silently dropped (run 1.5-F) |
| REST API v1 with Swagger 2 spec | Implemented and verified | `pkg/swagger/swagger.json`; `GET /api/v1/docs.json` returned 443 KB |
| REST API v2 with OpenAPI spec and JSON merge-patch | Implemented and verified | `pkg/routes/api/v2/`, `huma.go:135-138`; `GET /api/v2/openapi.json` returned 699 KB; `PATCH /api/v2/tasks/{id}` worked |
| API tokens with per-route scopes and expiry | Implemented and verified | `APIToken` `pkg/models/api_tokens.go:45-61`; a token without `tasks.delete` was refused |
| Auth: local accounts, TOTP | Implemented and verified (local login only) | `/register`, `/login` used; TOTP reported enabled by `/info`, not exercised |
| Auth: OpenID Connect | Requires configuration | `pkg/modules/auth/openid/`; not tested |
| Auth: LDAP | Requires configuration | `pkg/modules/auth/ldap/`; not tested |
| Webhooks: project-level and user-level, 26 events | Implemented and verified | `pkg/models/listeners.go:58-87`; event list in run 1.5-G |
| Webhook signing | Implemented and verified | HMAC-SHA256 of the body, hex, header `X-Vikunja-Signature` (`pkg/models/webhooks.go:407-415`); header present on every delivery |
| Webhook retries | Implemented but not tested | `WebhookDeliveryListener` (`pkg/models/listeners.go:~1198`), Watermill retry `pkg/events/events.go:160-161`; in-memory only |
| CalDAV | Implemented and verified (PROPFIND only) | `pkg/caldav/`, `pkg/routes/caldav/`; `PROPFIND /dav/principals/tester/` returned 207. Sync with a real client not tested |
| Backup: `dump` to zip (DB as JSON, files, config) | Implemented and verified | `pkg/cmd/dump.go:42`, `pkg/modules/dump/`; produced a 47-entry zip |
| Restore from dump | Implemented but not tested | `pkg/cmd/restore.go:34` |
| MCP endpoint | Implemented but not tested | `pkg/modules/mcp/`, route `/api/v2/mcp` listed by `/routes` |
| Plugins (Go source interpreted by yaegi) | Implemented but not tested | `pkg/plugins/`, `examples/plugins/example` |
| Time tracking, admin panel, audit logs, user invites | Requires configuration | Gated behind a licence key: `pkg/license/license.go:66-78`; `/info` returned `"enabled_pro_features":[]` |
| Docker deployment | Documented but not verified | `Dockerfile` read; no Docker daemon here |

### 1.4 Data model notes

- `tasks` (`pkg/models/tasks.go:93`): one row per task. `repeat_after` is seconds; `repeat_mode` is 0/1/2. `done_at` is a single timestamp. Soft delete via `deleted_at`, purged after 30 days.
- `task_reminders` (`task_reminder.go:50`): `reminder` (absolute time), optional `relative_period` + `relative_to`. No delivery state.
- `task_relations`, `task_comments`, `task_attachments` + `files`, `labels` + `label_tasks`, `saved_filters`, `subscriptions`, `task_assignees`, `webhooks`, `api_tokens`, `notifications`.
- 45 tables in a fresh SQLite database. None relates to money, people outside user accounts, or generic key/value metadata.
- Reminder and overdue recipients are derived from task subscriptions, with assignees flagged separately (`getTaskUsersForTasks`, `task_reminder.go:75-150`). In my runs the creating user received events without assigning or subscribing explicitly.

### 1.5 What I ran and observed

Setup: `VIKUNJA_DATABASE_TYPE=sqlite`, `VIKUNJA_SERVICE_TIMEZONE=America/Lima`, `VIKUNJA_WEBHOOKS_ENABLED=true`, `VIKUNJA_OUTGOINGREQUESTS_ALLOWNONROUTABLEIPS=true`, mailer off. A local Python HTTP receiver logged webhook deliveries. One project webhook and one user-level webhook, both with a secret.

**A. Repeating task, mark done.** Created task 1 with due date tomorrow, `repeat_after=86400`, one relative reminder (−1 h from due) and one absolute reminder.
- `POST /api/v1/tasks/1 {"done":true}` returned the same `id: 1`, `done: false`, `done_at` set to now, due date +1 day, both reminders shifted +1 day.
- Task counts afterwards: 1 undone, 0 done. No new task was created.
- The same response showed `repeat_after: 0`. The v1 update is a full replacement: every column in the fixed list at `tasks.go:1493-1508` is written, so a partial body wipes the rest. A second `{"done":true}` then closed the task for good and erased its due date and reminders (confirmed in SQLite: `done=1, due_date=NULL, repeat_after=0`, zero reminder rows).
- `PATCH /api/v2/tasks/{id}` with `application/merge-patch+json` does not have this problem (see B).

**B. Monthly repeat.** Task 4 due `2027-01-31T15:00Z`, `repeat_mode=1`, relative reminder −1 day. Two `PATCH {"done":true}` calls: due moved to 2027-02-28, then 2027-03-28. Other fields were preserved. The day of month is clamped and then stays clamped, so "month-end" drifts to the 28th.

**C. Reminders.** Task 2 (non-repeating, due two days ago) with an absolute reminder at 06:28:01Z and a relative reminder resolving to 06:29:16Z; task 3 (daily repeat) with a reminder at 06:28:06Z.
- `task.reminder.fired` arrived at 06:28:00 for tasks 2 and 3 and at 06:29:00 for task 2, on both webhooks, each once.
- Reminders fire at the start of the minute that contains them, so up to 59 s early.
- No reminder fired again in later minutes.

**D. Overdue event.** With the user's `overdue_tasks_reminders_time` set to 01:28 local, at 06:28:00Z the receiver got `task.overdue` for tasks 2 and 3 (project and user webhooks) and one batched `tasks.overdue` listing `[2, 3]` (user webhook). One firing observed; I did not wait a day to see the second.

**E. Restart.** Task 5 had a reminder at 06:31:20Z and the overdue time was moved to 01:31 local. I stopped Vikunja at 06:30:30Z and started it at 06:32:05Z.
- No `task.reminder.fired`, `task.overdue` or `tasks.overdue` for that minute arrived after restart, and no in-app notification was created for task 5.
- The cron resumed at 06:33:00 looking only at the 06:33 minute.
- No duplicates were produced either.

**F. Other features.** Label created and attached; comment created; attachment uploaded; `blocking` relation created; filter `done = false && labels in 1 && due_date < now` returned task 2; a date-math filter with parentheses and `like` returned three tasks; `s=restart` found task 5; a saved filter was stored. A task created with extra keys `amount`, `currency`, `metadata` came back without them.

**G. Webhook events offered** (`GET /api/v1/webhooks/events`): `project.deleted, project.purged, project.restored, project.shared.team, project.shared.user, project.updated, task.assignee.created, task.assignee.deleted, task.attachment.created, task.attachment.deleted, task.comment.created, task.comment.deleted, task.comment.edited, task.created, task.deleted, task.overdue, task.purged, task.reference.created, task.reference.deleted, task.reference.updated, task.relation.created, task.relation.deleted, task.reminder.fired, task.restored, task.updated, tasks.overdue`. User-level webhooks accept only `task.overdue`, `task.reminder.fired`, `tasks.overdue`.

**H. Late completion of a repeating task.** Task 3 was due 2026-12-19 and completed on 2026-12-22: the next due date became 2026-12-23, skipping the missed occurrences (`addRepeatIntervalToTime`, `tasks.go:2124-2149`).

**I. Footprint.** 111 MB RSS after about three minutes with a handful of tasks; 0.77 MB SQLite file; 75 MB binary. Not a load test.

**J. Dump.** `vikunja dump` wrote a zip with one JSON file per table plus uploaded files.

### 1.6 License and reuse

- AGPL-3.0-or-later for the API and frontend. Pro features in the same codebase are switched on by a licence key checked against `console.vikunja.io` / `check.vikunja.io` (`pkg/license/check.go:41-42`); with no key the check is skipped (`license.go:164-167`, confirmed in the startup log).
- **Use as an external service over REST/webhooks:** our own backend is a separate program and is not a derivative work merely by calling the API. This is the low-risk mode. If we modify Vikunja itself and expose it to users over a network, we must offer those users the modified source.
- **Fork or embed its Go packages:** the combined work falls under AGPL. Acceptable only if we are content to publish our backend under AGPL.
- **Reuse ideas:** the filter language, relative reminders, scoped API tokens and signed webhooks are patterns we can reimplement freely.
- This is an engineering reading, not legal advice.

### 1.7 Maturity observations

- 715 non-test and 512 test Go files under `pkg/`; dedicated suites for CalDAV, web and e2e; frontend e2e tests under `frontend/tests/e2e`; CI, mutation-testing and release workflows in `.github/workflows`.
- 17,530 commits in total; 3,180 in the last six months, of which 2,204 by the lead maintainer and several hundred by bot accounts (dependency updates and automation). Effectively a single-maintainer project with a high change rate.
- Security-minded details in the code: SSRF guard on outgoing requests, constant-time repeat calculation after a reported DoS (`tasks.go:2120-2123`), write-only webhook secrets.
- Two APIs coexist (v1 Swagger 2, v2 OpenAPI). v2 looks like the direction of travel; whether v1 will be retired is unknown.

### 1.8 Scenario assessment

| Scenario | Out of the box | What is missing |
|---|---|---|
| A. Bill tomorrow, remind daily until paid | Partial. A plain task with a due date yields one `task.overdue` event per day at the user's overdue time until done (email if a mailer is configured). | First tick comes only after the due date has passed; one fixed time of day per user; ticks lost during downtime; a webhook-to-Telegram adapter is ours to build |
| B. Pay brother at month-end, amount later | Partial. Task with due date; the amount can only go into title, description or a comment. | No amount field, no person entity; monthly repeat drifts off month-end |
| C. Loan 500, repayments 200 + 100, 200 outstanding | Not supported. | Ledger, balance and settlement logic are all custom. `percent_done` could mirror progress but nothing computes it |
| D. Invoice request, daily follow-ups, attempts log, attachment, stop on receipt | Partial. Comments serve as the attempts log, attachments work, daily overdue event until done. | Attempts are free text, not structured; same follow-up limits as A |
| H. Owe / owed / waiting, grouped by person | Not supported as such. Labels like `person:brother` plus saved filters give lists per person. | No amounts, no sums, no grouping in the API |
| I. Restart without lost or duplicated reminders | Fails on "lost" (run E). No duplicates observed. | Needs an external scheduler with delivery state |
| K. Snooze until Friday, then daily | Not supported. Moving the due date to Friday approximates it for the overdue event. | No snooze state; the original due date is overwritten |

### 1.9 Scores (0–5)

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 2 | Descriptions, comments, attachments, search and filters verified; it is a task store, not a knowledge base |
| Task & obligation management | 4 | Rich verified task model, relations, labels, filters; no custom fields |
| Conditional follow-up engine | 2 | Daily overdue event verified once; no per-task policy, no snooze, no catch-up |
| Financial obligations & partial payments | 0 | Nothing in the schema; extra fields are dropped |
| People & relationships | 1 | Only user accounts and labels |
| API & extensibility | 4 | Two documented APIs, scoped tokens, signed webhooks all verified; v1 full-replace update is a trap |
| Linux/Docker deployment | 4 | Single binary + SQLite verified; Docker image read, not run |
| Reliability & data integrity | 3 | Migrations and dump verified; reminders lost across a restart; event bus in memory |
| Resource efficiency | 4 | 111 MB RSS idle, no required side services |
| License & reuse compatibility | 3 | Fine as a separate service; AGPL blocks embedding in a non-AGPL backend |

### 1.10 Open questions

- Does `task.overdue` fire every day for weeks without drift? Needs a multi-day run.
- Behaviour with two instances against one database (duplicate reminders?). Not tested.
- Email reminder content and reliability. Needs an SMTP sink.
- Restore from a dump onto a different database engine. Not tested.
- Whether API v1 remains supported long term.
- CalDAV round-trip with a real client, including repeating tasks.

---

## Part 2 — Donetick

### 2.1 Verdict

Donetick is a household chore tracker with a stronger recurrence engine than Vikunja and one design choice we should copy: reminders are rows in a persisted outbox with a sent flag, so reminders that came due during downtime are delivered after restart (verified).

Answer to the key question: its model is not more appropriate than Vikunja's for persistent obligations at this commit.
- "Nagging" exists only as a stored flag. The repository query that would implement it has no caller, and a 2025 migration folded the flag into a list of at most five fixed reminder offsets.
- So follow-up is bounded: at most five reminders per occurrence, then silence.
- Snooze and skip do not re-plan reminders (verified): stale reminders for the old due date stay queued and none are created for the new one.
- A chore that is already overdue when created gets no reminders at all (verified).
- I hit a validation bug that made every chore list call fail until the database was repaired by hand.

It is worth mining for ideas (outbox, completion history, recurrence types), not worth adopting as a component.

### 2.2 Architecture

```mermaid
flowchart LR
  subgraph Clients
    APP[Web / mobile app - separate frontend repo]
    EXT[API-token clients - /eapi/v1 and /api/v1]
    AI[MCP clients - /mcp, off by default]
  end
  subgraph Donetick[Single Go binary - Gin + fx + GORM]
    H[Handlers: chore, circle, thing, label, project, filter, reward]
    PL[NotificationPlanner<br/>writes outbox rows]
    SCH[Scheduler goroutines<br/>3 min send loop, 30 min digest]
    NT[Notifier: Telegram, Pushover, Discord, FCM / Bridge]
    EVP[EventsProducer<br/>circle webhook]
    RT[Realtime SSE]
  end
  DB[(SQLite pure-Go or Postgres<br/>GORM automigrate + data migrations)]
  ST[(storage: local or S3)]
  APP --> H
  EXT --> H
  AI --> H
  H --> DB
  H --> PL --> DB
  SCH --> DB
  SCH --> NT
  SCH --> EVP --> WHK[Webhook URL]
  H --> EVP
  H --> RT
  H --> ST
```

- **Stack.** Gin, uber/fx, GORM; SQLite through the pure-Go `glebarez/sqlite` driver or Postgres (`internal/database/database.go:18,61-77`). Builds with `CGO_ENABLED=0` (`Dockerfile`).
- **Migrations.** GORM auto-migration plus named data migrations recorded in a `migrations` table (11 rows applied on first start) and three SQL files in `internal/database/migrations/`.
- **Scheduler.** Plain goroutines with `time.Sleep` (`internal/notifier/scheduler.go:61-68,224-243`): notification send loop every 3 minutes, digests every 30 minutes, daily clean-ups. The config keys `scheduler_jobs.due_job / overdue_job / pre_due_job` are declared (`config/config.go:147-149`) and not read anywhere else.
- **Deployment.** Alpine image, port 2021, config chosen by `DT_ENV`, health check on `/api/v1/health`.

### 2.3 Capability table

| Capability | Classification | Evidence |
|---|---|---|
| Chore model: name, description, priority, status, points, labels, project/section, assignees, completion window, approval, privacy | Implemented and verified (create/read) | `internal/chore/model/model.go:76-112` (`Chore`) |
| Recurrence types: once, daily, weekly, monthly, yearly, interval (hours…years), days of week, day of month, nth weekday of month/quarter, adaptive, trigger, no_repeat, always | Partially implemented | `model.go:20-33`, `internal/chore/scheduler.go:105-300`. Verified: once, daily. The rest is code read; "adaptive" carries a TODO at `scheduler.go:163` |
| Due-date-based vs completion-based scheduling (`isRolling`) | Implemented but not tested | `scheduler.go:119-127` |
| Schedule bounds / completion limit | Implemented but not tested | `internal/chore/model/bounds.go`, `repo/repository.go:1097-1103` |
| Completion advances the same chore, writes a history row | Implemented and verified | `repo/repository.go:1044-1119` (`CompleteChore`); run 2.5-B |
| Completion history with status (completed, skipped, rescheduled, missed, pending approval, rejected) and note | Implemented and verified | `ChoreHistory` `model.go:126-152`; statuses 1, 2 and 6 observed |
| Skip | Implemented and verified | `handler.go:2066` (`SkipChore`); history status 2 |
| Reschedule (snooze by moving due date) | Partially implemented | `handler.go:2211-2325` moves the date and logs history status 6, but does not re-plan reminders (run 2.5-D) |
| Undo completion | Implemented but not tested | `handler.go:4769` |
| Subtasks | Implemented but not tested | `internal/subtask/model/model.go`; a chore with one subtask was created, completion of subtasks not exercised |
| Points and rewards | Implemented but not tested | `internal/points/`, `internal/reward/` |
| Reminder offsets around the due date (minutes/hours/days, before or after) | Implemented and verified | `NotificationTemplate` `model.go:202-212`, `generateNotificationsFromTemplate` `internal/notifier/service/planner.go:~345-395`; run 2.5-A |
| More than five reminder offsets per chore | Not supported | `MAX_TEMPLATES = 5` `model.go:18,483-485`; six offsets corrupt chore listing (run 2.5-E) |
| Nagging / notify until completed | Not supported | Flag at `model.go:195`; `GetOverdueChoresForNotification` (`repo/repository.go:1372`) has no caller; migration `20250622_migrate_notification_templates` moved the flags into offsets |
| Manual nudge | Implemented but not tested | `POST /api/v1/chores/:id/nudge`, `handler.go:4540` |
| Reminders for a chore already overdue at creation | Not supported | Offsets in the past are skipped (`planner.go:366-370`); run 2.5-A, chore 2 got no rows |
| Persisted notification outbox, catch-up after restart | Implemented and verified | `Notification` `internal/notifier/model/model.go:8-20`; 15-hour look-back `scheduler.go:186`; run 2.5-C |
| Retry of failed sends | Not supported | Every fetched row is marked sent, including failed ones (`scheduler.go:206-221`, `repo/repository.go:74-82`) |
| Notification target: webhook (circle webhook URL) | Implemented and verified | `internal/events/producer.go`; events `task.created, task.reminder, task.completed, task.skipped` received |
| Webhook signing | Requires configuration | `webhook.signing_secret`; HMAC-SHA256 header `X-Donetick-Signature` (`internal/webhook/sign.go:19,33`); unset in my run, deliveries were unsigned |
| Notification targets: Telegram, Pushover, Discord | Requires configuration | `internal/notifier/service/{telegram,pushover,discord}`; not tested. Telegram code is send-only: no update polling found |
| Mobile push (FCM direct or via hosted Donetick Bridge) | Requires configuration | `internal/notifier/service/fcm`, `internal/bridge`; not tested |
| MQTT | Not supported | No reference in Go sources |
| Daily/weekly digest | Implemented but not tested | `internal/notifier/service/digest.go:53` |
| Users, circles (household), roles, sub-accounts | Implemented and verified (single user) | `internal/circle/`, `internal/user/`; multi-user flows not exercised |
| "Things" (text/number/boolean state, history, can trigger chores, can be changed by completion actions) | Implemented but not tested | `internal/thing/model/model.go:11-20`, `internal/chore/model/completion_action.go:11-49` |
| Labels, projects with board sections, saved filters | Implemented but not tested | `internal/label/`, `internal/project/`, `internal/filter/` |
| Attachments on chores (local or S3) | Implemented but not tested | `internal/storage/` |
| API tokens with scopes and expiry | Implemented and verified | `internal/auth/scopes.go:14`; a token without `chores:delete` was refused with `insufficient_scope` |
| External API `/eapi/v1` (header `secretkey`) | Implemented and verified | `internal/chore/api.go`, `internal/auth/api_middleware.go:16`; complete via eapi worked |
| OpenAPI documentation | Partially implemented | `docs/swagger.json` is Swagger 2.0 with 56 paths; the server registered 155 routes; `/eapi` paths are absent from the spec |
| MCP server | Requires configuration | `internal/mcp/`, `mcp.enabled: false` by default; not tested |
| Realtime (SSE) | Implemented but not tested | `internal/realtime/` |
| Auth: local, OAuth2/OIDC, MFA | Requires configuration (OIDC, MFA) | Local signup/login verified; `oauth2` config block; `internal/mfa/` |
| iCal feed of chores | Implemented but not tested | `internal/calendar/` |
| Time zones | Implemented but not tested | Per-chore time zone, falls back to UTC (`scheduler.go:302-320`) |
| Backup/restore tooling | Not supported | No dump or restore command found; back up the SQLite file or Postgres database |
| Docker deployment | Documented but not verified | `Dockerfile`, `docker-compose.yaml` read |

### 2.4 Data model notes

- `chores`: one row per chore; `next_due_date` is the single live occurrence; `frequency_type`, `frequency`, `frequency_meta_v2` (JSON), `notification_meta_v2` (JSON with `templates`), `is_rolling`, `is_active`.
- `chore_histories`: one row per completion, skip or reschedule, with `due_date`, `performed_at`, `notes`, `status`, `points`.
- `notifications`: outbox with `chore_id`, `user_id`, `type` (platform), `target_id`, `scheduled_for`, `is_sent`, `raw_event`. Sent rows are purged after 10 days (`scheduler.go:31`); re-planning a chore deletes its rows.
- `things`, `thing_histories`, `thing_chores`; `sub_tasks`; `labels`, `chore_labels`; `projects`, `project_sections`; `circles`, `user_circles`; `api_tokens`; `time_sessions`; `points_histories`, `rewards`.
- Hosted-service tables (`stripe_*`, `revenue_cat_*`, `subscriptions`) exist in a self-hosted database too. A self-hosted profile reported `"subscription":"active"` with expiry 2999; some notification preferences are gated on a "plus" flag (`internal/user/model/notification_preference.go:258-276`). What a self-hosted user actually loses, if anything, is unknown.

### 2.5 What I ran and observed

Setup: `DT_ENV=selfhosted`, SQLite, port 12021, debug logging, `webhook.allow_loopback: true`. One user; notification target type 3 (webhook); circle webhook pointing at a local receiver.

**A. Reminder planning.** Chore 1 (`once`, due in 100 s) with offsets 0 m, +2 m, +4 m, +1 d, +2 d and `nagging: true`: five rows appeared in `notifications`, typed `due`, `overdue` ×4. Nothing beyond the fifth offset was planned, and the `nagging` flag had no effect. Chore 2 (`daily`, due three days ago, offset 0 m): no rows.

**B. Completion and history.** Chore 2 completed twice (once through `/eapi/v1/chore/2/complete`, once through `/api/v1/chores/2/do` with a note), then skipped. `next_due_date` advanced one day each time from the old due date (19 → 20 → 21 → 22 Dec), not from now, so a late chore stays overdue until it catches up. History held three rows with the original due date, timestamp, status and note. Webhook events `task.completed` ×2 and `task.skipped` arrived.

**C. Delivery and restart.** Chore 1 was due 06:29:48Z. `task.reminder` arrived at 06:30:25 (`due`) and 06:33:25 (`overdue`), i.e. on the 3-minute poll. I stopped the process at 06:33:36 with the 06:33:48 reminder pending and restarted at 06:34:20: that reminder was delivered at 06:34:21, once. Earlier reminders were not re-sent.

**D. Snooze and skip.** Chore 4 (`daily`, due in 20 min, offsets 0 m and +1 d) had two pending rows. After `PUT /chores/4/dueDate` to 25 Dec, and again after a skip that moved it to 26 Dec, the same two rows remained, still scheduled for 22 and 23 Dec. No rows existed for the new dates. The update call also requires the chore's current `updatedAt`.

**E. Validation bug.** `POST /api/v1/chores/` with six offsets returned `{"error":"Failed to reload created chore","res":3}` and left row 3 in the database. From then on `GET /api/v1/chores/` and `GET /eapi/v1/chore` both failed with `Scan error on column ... notification_meta_v2: templates cannot exceed 5 items (got 6)`, and `DELETE /api/v1/chores/3` failed too. The limit is enforced when reading (`model.go:455,483-485`) and not when writing.

**F. Completing a one-off.** Completing chore 1 set `is_active = false`, `next_due_date = NULL` and removed its pending reminders.

**G. Footprint.** 83 MB RSS shortly after start; 0.56 MB SQLite file; 115 MB unstripped binary.

### 2.6 License and reuse

- `LICENSE.md` is the AGPL-3.0 text. The same service-versus-embedding reasoning as for Vikunja applies.
- **Reuse code or fork:** not recommended. AGPL obligations plus the defects above, and the product is shaped around households (circles, points, rewards, approvals).
- **Use as an external service:** possible but adds little over Vikunja and has weaker API documentation.
- **Reuse ideas:** yes. The outbox table with `scheduled_for` / `is_sent`, re-planning on every chore mutation under a per-chore lock (`planner.go:39-62`), the history row per completion/skip/reschedule, and the recurrence taxonomy.

### 2.7 Maturity observations

- 166 non-test and 89 test Go files; CI runs `go test ./...` (`.github/workflows/go-build.yml:64`). I did not run the test suite.
- 804 commits in total, 241 in the last six months, about three quarters by one author under two names.
- Pre-1.0 versioning (`v0.1.92-beta.2`). Tested at HEAD, four commits past a beta tag, so the bugs in 2.5-D and 2.5-E may not be present in the latest stable tag (`v0.1.91`); that needs a re-test.
- Dead code and unused config around nagging and pre-due jobs suggest the notification design changed recently.

### 2.8 Scenario assessment

| Scenario | Out of the box | What is missing |
|---|---|---|
| A. Bill tomorrow, remind daily until paid | Partial. Offsets 0, +1 d, +2 d, +3 d, +4 d give five reminders, then nothing. | Unbounded daily follow-up |
| B. Pay brother at month-end, amount later | Partial. `day_of_the_month` recurrence exists (code read); amount only as free text. | Amount, person |
| C. Loan with partial repayments | Not supported. A numeric Thing changed by completion actions could hold a counter, but that is not a ledger. | Everything financial |
| D. Invoice follow-ups with attempts log and attachment | Partial. History notes per completion, attachments (code read), five reminders. | Structured attempts, unbounded follow-up |
| H. Owe / owed / waiting by person | Not supported. | Amounts, counterparties, grouping |
| I. Restart without lost or duplicated reminders | Passes for the tested case (run C). | Failed sends are never retried; up to 3 min latency; reminders older than 15 h are dropped |
| K. Snooze until Friday, then daily | Fails (run D): stale reminders keep the old dates, none for the new date. | Re-planning on reschedule |

### 2.9 Scores (0–5)

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 1 | Chore descriptions and history notes only |
| Task & obligation management | 3 | Strong recurrence and verified history; household-shaped, list API broke on bad input |
| Conditional follow-up engine | 2 | Persisted outbox with catch-up verified; capped at five reminders, nagging is dead code, snooze leaves stale reminders |
| Financial obligations & partial payments | 0 | Nothing in the schema |
| People & relationships | 1 | Circle members only |
| API & extensibility | 3 | Scoped tokens and webhook verified; spec covers about a third of the routes |
| Linux/Docker deployment | 4 | Static binary + SQLite verified; image not run; UI ships separately |
| Reliability & data integrity | 2 | Verified listing-breaking validation gap; failed sends marked as sent |
| Resource efficiency | 4 | 83 MB RSS idle, no side services |
| License & reuse compatibility | 3 | AGPL: usable as a service, not embeddable in a non-AGPL backend |

### 2.10 Open questions

- Do the snooze and six-offset defects exist in the stable `v0.1.91` tag?
- Do stale reminders actually fire after a snooze? The send query does not check the chore's current due date (`repo/repository.go:83-100`), so by code they would; I did not wait for one.
- Telegram, Pushover, Discord and FCM delivery behaviour, including error handling.
- Behaviour of `isRolling`, `day_of_the_month` at month-end, and DST transitions.
- What the "plus" gating means on a self-hosted instance.

---

## Part 3 — Comparison and implications

| Question | Vikunja | Donetick |
|---|---|---|
| Completing a recurring item | Same row reopened, no history | Same row advanced, history row written |
| Late completion | Jumps to the next future occurrence | Advances one interval from the old due date |
| Reminder storage | Timestamps without delivery state | Outbox rows with sent flag |
| Missed during downtime | Lost (verified) | Delivered on restart within 15 h (verified) |
| Follow-up until done | Daily overdue event, unbounded, one time of day per user | At most five offsets per occurrence |
| Snooze | None | Moves date, reminders not re-planned (verified) |
| Money, people, custom fields | None | None |
| API documentation | Swagger 2 (v1) and OpenAPI (v2), served by the binary | Swagger 2.0, partial |
| Backup tooling | `dump` / `restore` | None |

Facts established here:
1. Neither project can hold financial obligations, partial payments or a counterparty. Scenarios C and H need custom development under any option.
2. Neither project has an "until condition X" follow-up policy with snooze. Vikunja's daily overdue event is the closest thing and is stateless.
3. Vikunja is the stronger general task layer by a clear margin on API, documentation, backup and breadth of verified features.

Recommendations that follow (my assessment, for the consolidation step):
- If a task layer is reused, use Vikunja as a separate service through API v2 and webhooks. Do not fork it and do not import its packages unless the whole backend is to be AGPL.
- Keep obligations, ledger, people and the follow-up engine in our own backend. Link to a Vikunja task by id where a visible to-do is useful; treat Vikunja as a projection, not the record.
- Build the follow-up engine ourselves, borrowing Donetick's outbox design: a persisted schedule with delivery state, re-planned on every mutation, with catch-up on start. Add what both lack: unbounded policies, snooze, retry of failed sends.
- Never drive obligations through Vikunja's `repeat_after`. Use `PATCH /api/v2` rather than `POST /api/v1` for partial updates.
- Do not adopt Donetick as a component.
