# 05 — Monica and Kindred (personal CRM workstream)

Research date: 2026-12-22. Method: **static analysis only** (git history, migrations, models, routes, jobs, Docker files, LICENSE). Nothing was executed: no Docker daemon, no PHP/Python runtime run, no tests run. Therefore no capability below is classed "Implemented and verified"; the highest class used is "Implemented but not tested (code read)".

Clones inspected:

| Repo | Path | Ref inspected |
| --- | --- | --- |
| monicahq/monica | `/tmp/claude-0/s/360780241937/scratchpad/repos/monica` | `main` @ `969e426d9` (2026-12-21), plus `origin/4.x` @ `32028ce3c`, `origin/5.x` @ `dab74273a` via `git show` |
| pike00/Kindred | `/tmp/claude-0/s/360780241937/scratchpad/work-crm/Kindred` | default branch, last commit 2026-12-17, tag `v0.2.132` |
| Shaburanigdu/contact-catalog (alternate "Kindred") | `/tmp/claude-0/s/360780241937/scratchpad/work-crm/contact-catalog` | default branch, last commit 2026-11-24 |

Evidence paths are relative to the repo root. For Monica, a path with no branch prefix means `main` (v6 preview); `4.x:` / `5.x:` prefixes mean that branch.

---

# Part 1 — Monica (monicahq/monica)

## 1.1 Summary verdict

Monica is **three different codebases under one name**, and the answer to almost every question depends on which one is meant:

| Line | Branch / tags | State (facts from git) | What it is |
| --- | --- | --- | --- |
| **4.x** ("classic") | `4.x`, tags up to `v4.1.2` (2024-05-04) | 3,788 commits; **zero commits since 2024-05-04**. Last *stable* tag of the project. Laravel 9 / PHP ^8.1 (`4.x:composer.json:12,29`) | The well-known Monica: contacts, activities, calls, conversations, tasks, **debts**, gifts, journal, documents, full REST API (Passport), CardDAV. |
| **5.x** ("chandler" rewrite) | `5.x`, `beta`, tags `v5.0.0-beta.1` (2023-06-03) … `beta.5` (2025-04-22) | 970 commits; never left beta; 53 commits since 2025-05, last 2026-10-28 (CI/login fixes). Laravel 12 / PHP ^8.3 | Vault-based rewrite with loans, modules, Telegram reminders — but its REST API is only `users` and `vaults` (`5.x:routes/api.php:18-24`). |
| **6.0 preview** | `main`, `preview`, tags `v6.0.0-preview.1` (2026-11-24) … `preview.3` (2026-12-20) | 787 commits; history starts 2026-08-06 with "chore: first commit", then "rename OfficeLife to Monica across the codebase (monicahq/erica#2)". **No merge base with 5.x** (`git merge-base origin/5.x origin/main` returns nothing). Laravel 13 / PHP ^8.4 (`composer.json:23,32`) | A third, from-scratch product: template-driven contacts, life events, relationships, reminders with a delivery engine, possessions, knowledge notes, complete JSON API, MCP server, CardDAV. **No debts/loans-of-money feature at all.** |

**Which line is stable and deployable today?** Only **4.x (v4.1.2)** carries a non-pre-release tag, and it has been unmaintained for 31 months on an end-of-life framework version. 5.x never shipped a stable release and is evidently superseded. 6.0 is a four-month-old preview under very heavy churn (787 commits in ~4.5 months, three preview tags in four weeks). There is **no line that is both stable and maintained**. (Unknown: whether the official Docker Hub `monica` image still tracks 4.x — not checkable from the clone.)

**Verdict for our platform:** do not fork, and do not adopt as the system of record for people. Monica 6 is the most interesting *design reference* in this workstream (reminder rule → occurrence → notification pipeline; directed relationship types; "resolve contact" endpoint; MCP + OpenAPI over the same actions), but it has no money model, no daily cadence, no "until condition" follow-up, is AGPL-3.0-or-later, and is a preview. Use it as a source of ideas; optionally offer a one-way import/CardDAV bridge later.

## 1.2 Architecture (v6 preview, `main`)

- **Framework:** Laravel 13, PHP ^8.4, Blade + JS front end (`composer.json:23,32`); optional Octane/FrankenPHP image (`resources/docker/octane-frankenphp/`).
- **Layers:** `app/Actions/*` (one class per use-case, e.g. `CreateReminder`, `AnswerReminderOccurrence`), `app/Http/Controllers/{App,Api}`, `app/Mcp/Tools/*` (317 MCP tool classes wrapping the same actions), `app/Jobs/*`, `app/Models/*` (~130 models), `app/Http/Dav/*` (Sabre CardDAV/CalDAV backends).
- **Database:** `config/database.php:42-109` defines sqlite, mysql, mariadb, pgsql, sqlsrv; CI matrix runs sqlite, mysql, mariadb, pgsql (`.github/workflows/tests.yml:81`). `.env.example:91` defaults to sqlite; `compose.yaml` uses MariaDB LTS. 201 migration files / 128 `Schema::create`.
- **Search:** Laravel Scout, default `SCOUT_DRIVER=database` (`.env.example:245`) with DB full-text indexes on contacts/life events (`database/migrations/2026_08_09_000007_create_contacts_table.php:65-67`); Meilisearch/Typesense optional (dev deps, CI "Search" suite).
- **Auth:** Sanctum personal access tokens as scoped API keys (`app/Actions/CreateApiKey.php:42`, scopes → abilities), plus Passport OAuth for mobile apps and MCP clients (`routes/api.php:233` `auth:sanctum,api`; `routes/ai.php` `Mcp::oauthRoutes()`), passkeys, 2FA, magic links, OIDC socialite.
- **Queue/scheduler:** DB-backed queue (`compose.yaml` `QUEUE_CONNECTION: database`); a `queue` container runs `php artisan queue:work --queue=high,default,low` (`resources/docker/queue.sh`); a `cron` container runs `php artisan schedule:work` (`resources/docker/cron.sh`). Schedule is in `routes/console.php:39-57`.
- **Integrations:** email (Resend/SMTP), Telegram bot (webhook registration, `app/Models/TelegramWebhookRegistration.php`, `app/Actions/RegisterTelegramWebhook.php`), SMS via Vonage (feature-flagged `app/Features/SmsNotifications.php`), Stripe billing (hosted only), S3 storage, Sentry.
- **Tenancy:** one user per account (`docs/portal/ROADMAP.md` "There is one person per account … `users.account_id` unique"); many vaults per account; a contact lives in exactly one vault.

```mermaid
flowchart LR
  subgraph Clients
    Web[Blade web UI]
    Mob[iOS/Android apps - OAuth]
    Agent[AI agents - MCP]
    Scripts[Scripts - API keys]
    Dav[Phones - CardDAV]
  end
  Web --> App
  Mob --> API
  Scripts --> API
  Agent --> MCP
  Dav --> DAV
  subgraph Monica6[Monica 6 container: Apache or FPM or FrankenPHP]
    App[Web controllers]
    API[/api/v1 JSON API + OpenAPI/]
    MCP[/mcp server - laravel/mcp/]
    DAV[/dav Sabre CardDAV + read-only CalDAV/]
    Actions[app/Actions use-cases]
    App --> Actions
    API --> Actions
    MCP --> Actions
    DAV --> Actions
  end
  Actions --> DB[(MariaDB / MySQL / PostgreSQL / SQLite)]
  Cron[cron container: schedule:work] -->|every 5 min DeliverDueNotifications; daily GenerateDueReminderOccurrences| Q
  Q[queue container: queue:work high,default,low] --> DB
  Q --> Mail[Email]
  Q --> TG[Telegram bot]
  Q --> SMS[Vonage SMS]
```

## 1.3 Capability table

Classification legend as specified by the task. "INT" = Implemented but not tested (code read).

### Monica 6.0 preview (`main`)

| Capability | Class | Evidence |
| --- | --- | --- |
| Contact model (names, nickname, maiden name, `is_me`, `is_partial`, archive, favourite, soft delete, slug+uuid) | INT | `database/migrations/2026_08_09_000007_create_contacts_table.php:22-63` |
| Custom fields / templates (versioned structures, sections, fields, repeater rows) | INT | models `Template`, `Structure`, `StructureVersion`, `Section`, `Field`, `FieldValue`, `FieldValueRow`; `routes/api.php:478-503` |
| Relationships: directed/symmetric typed links with status, start/end dates, notes | INT | `database/migrations/2026_09_10_000005_create_relationships_table.php:22-38`; `…2026_09_07_000001_create_relationship_types_table.php:20-40` (`role_a`, `role_b`, `is_symmetric`); API `routes/api.php:676-684` |
| Groups (households etc.), group notes/files/reminders | INT, Requires configuration (flag `groups`) | `app/Features/Groups.php`; `routes/api.php:700-726` |
| Interaction history / timeline: "life events" with types, participants, narrative, duration, `last_interaction_at` rollup | INT | `…2026_09_23_000000_create_life_events_table.php:23-53`; `contacts.last_interaction_at` (`create_contacts_table.php:47`); `app/Jobs/RecordLastInTouchOfTheDay.php` |
| Dedicated call / conversation / activity entities (as in 4.x) | Not supported (folded into life-event types) | no such models in `app/Models` |
| Notes on a contact | Partially implemented — free-text via template fields; first-class notes exist only as vault "knowledge notes" (Markdown, folders) and group notes | `…2026_10_27_000007_create_knowledge_notes_table.php:21-31`; `app/Models/GroupNote.php` |
| Reminders: rule (manual or derived from a date field) → pre-generated occurrences → notifications | INT | `…2026_09_02_000000_create_reminders_table.php:23-50`; `…000001_create_reminder_occurrences_table.php:21-42`; `…000003_create_notifications_table.php:21-50` |
| Reminder recurrence | Partially implemented — `once`, `weekly`, `monthly`, `yearly` × `frequency_interval`; **no daily cadence** | `app/Enums/ReminderCadenceEnum.php:17-20` |
| Reminder answer ("I remembered" / "I forgot") — closes one occurrence; no re-nag until done | INT (answer); Not supported (nag-until-condition) | `app/Enums/ReminderAnswerEnum.php:14-15`; `app/Actions/AnswerReminderOccurrence.php` (`answer()`, `abandonPendingNotifications()`); unique `notifications_told_once_unique` (`create_notifications_table.php:46`) means each occurrence is told once per channel |
| Delivery channels: in-app, email, Telegram, SMS | INT for in-app/email; **Requires configuration** for Telegram (bot token + `laravel-notification-channels/telegram`, which is only in `require-dev`/`suggest`: `composer.json:66,83`) and SMS (Vonage + flag) | `app/Enums/NotificationChannelEnum.php:17-20`; `.env.example:201-216`; `app/Models/NotificationChannel.php` |
| Delivery engine: DB sweep every 5 min, bounded retries, channel auto-disable, digests | INT | `routes/console.php:55-57`; `app/Jobs/DeliverDueNotifications.php` (`makeTheNotifications`, `handOutWhatMayGo`); `notifications.attempts`, `notification_channels.consecutive_failures` |
| Keep-in-touch rhythm per contact (every N days/weeks/months/years, snooze) | INT | `…2026_12_07_000002_create_contact_rhythms_table.php:19-26`; `routes/api.php:648-653`; `app/Jobs/SendKeepInTouchDigests.php` |
| Tasks | Not supported as an entity (only a checkbox toggle inside knowledge notes: `app/Actions/ToggleKnowledgeNoteTask.php`) | no task model/migration |
| Important dates | INT — date fields in templates generate reminders (`reminders.field_value_id`, `source = field_value`); non-Gregorian calendars (`recurring_date_occurrences`) | `create_reminders_table.php:30-33`; `…2026_12_17_000002_create_recurring_date_occurrences_table.php` |
| **Money debts / loans ("you owe / owes you")** | **Not supported** | no `debt`/`loan` money table among 128 created tables; only `possession_loans` |
| Lending/borrowing of **objects** (lent/borrowed, planned/active/returned, due date, deposit amount+currency) | INT | `…2026_11_12_000004_create_possession_loans_table.php:24-46`; `app/Enums/PossessionLoanDirectionEnum.php:17-18` |
| Partial repayments / ledger | Not supported | — |
| Gifts | Not supported as an entity (unknown whether a marketplace template covers it) | no gift model |
| Journal | Partially implemented — life events double as a journal/timeline (`routes/api.php:688-689` life-events, life-event-slices) | — |
| Documents / files | INT, Requires configuration (flag `file-upload`) | `app/Models/File.php`, `app/Features/FileUpload.php`, `routes/api.php:694` |
| REST API `/api/v1` — broad coverage (contacts, relationships, reminders, occurrences, life events, groups, knowledge, possessions, templates, exports, imports, search) | INT | `routes/api.php:227-741` (~257 non-GET route declarations plus GET/QUERY routes) |
| API auth: scoped API keys (Sanctum) + OAuth2 (Passport) | INT | `routes/api.php:233`; `app/Actions/CreateApiKey.php:42-79`; `app/Http/Middleware/EnsureApiTokenIsAccepted.php` |
| OpenAPI document | INT | `routes/web.php:297` (`docs/api/v1/openapi`); `app/Actions/BuildOpenApiDocument.php` |
| **MCP server (first-party, in-repo)** | INT, Requires configuration (flag `mcp-server`; OAuth or key) | `routes/ai.php` (`Mcp::web('mcp', MonicaServer::class)`); `app/Mcp/Servers/MonicaServer.php`; 317 files in `app/Mcp/Tools`; `composer.json` `laravel/mcp ^1.0` |
| Contact resolution endpoint (name → contact, for agents) | INT | `routes/api.php:612` (`contacts/resolve`), `app/Actions/ResolveContact.php` |
| Outbound webhooks (events pushed to our backend) | **Not supported** — the only webhooks are inbound (Telegram, Stripe, Resend) | grep `webhook` in `app/`: `RegisterTelegramWebhook`, `StripeEvent`, `RecordEmailDeliveryOutcome` only |
| CardDAV (two-way contacts) | INT, Requires configuration (flag `carddav`) | `app/Http/Dav/AddressBookBackend.php`, `VCardMerger.php`; `routes/web.php:363-365` |
| CalDAV | Partially implemented — read-only calendar | `app/Http/Dav/ReadOnlyCalendar.php:16` |
| vCard import/export | INT (flag `vcard-export` for export) | `app/Actions/ImportVCard.php`, `ExportContactVCard.php`; `routes/api.php:608` |
| Full account export (JSON, async) / import; Monica 4 import | INT | `app/Jobs/BuildAccountExport.php`, `app/Actions/WriteAccountExport.php:667-689`; `app/Console/Commands/ImportAccountCommand.php:36` ("Import a Monica 4 export"); `routes/api.php:729-736` |
| Multi-vault | INT | `vaults` table; `routes/api.php:359` |
| Multi-user / sharing inside an account | Not supported (one user per account); read-only share links exist (`app/Models/ShareLink.php`) | ROADMAP statement above |
| Works without an LLM | INT — no LLM dependency in `composer.json`; README: "does not have built-in AI" | `README.md` |
| Docker deployment | INT (documented compose is labelled a *development* environment) | `compose.yaml:1-3`; `resources/docker/{apache,fpm,fpm-alpine,octane-frankenphp}/Dockerfile`; `.github/workflows/docker.yml:24` (ghcr.io) |

### Monica 5.x beta (`5.x`)

| Capability | Class | Evidence |
| --- | --- | --- |
| Loans/debts: `type` (`debt`/`loan`), `name`, `amount_lent` (integer minor units), `currency_id`, `loaned_at`, `settled` bool, `settled_at`; M:N loaner/loanee contacts | INT | `5.x:database/migrations/2022_03_23_005751_create_loans_table.php:20-38`; `5.x:app/Models/Loan.php:21-23` |
| Partial repayments | **Not supported** — settlement is a boolean toggle | `5.x:app/Domains/Contact/ManageLoans/Services/ToggleLoan.php:63-66` |
| Reminders with per-user notification channels incl. Telegram, processed every minute | INT | `5.x:routes/console.php:27`; `5.x:app/Domains/Settings/ManageNotificationChannels/Services/SendTestTelegramNotification.php`; `5.x:composer.json:24` |
| REST API | **Partially implemented — only `user(s)` and `vaults`** | `5.x:routes/api.php:18-24` |
| Tasks, notes, calls, goals, journals/posts, gifts lookups, groups | INT (model-level only) | `5.x:app/Models/{ContactTask,Note,Call,Goal,Journal,Post,GiftOccasion,Group}.php` |

### Monica 4.x stable (`4.x`, v4.1.2)

| Capability | Class | Evidence |
| --- | --- | --- |
| Debts: `contact_id`, `in_debt` (`yes` = I owe / `no` = owed to me), `status` (`inprogress`/complete), `amount`, `currency_id`, `reason` | INT | `4.x:database/migrations/2017_05_30_023116_create_money_table.php:15-23`; `4.x:…2020_04_24_212138_update_amount_format.php:28-31`; `4.x:app/Models/Contact/Debt.php:77-101` (`scopeInProgress`, `scopeDue`, `scopeOwed`) |
| Partial repayments / payment ledger | **Not supported** — one row per debt, status flag only | same files |
| REST API covering contacts, relationships, notes, calls, conversations, activities, reminders, tasks, gifts, **debts**, journal, documents, photos, tags | INT | `4.x:routes/api.php:21-144` (e.g. `:108` `apiResource('debts')`, `:99` tasks, `:94` reminders) |
| API auth: OAuth2 / personal tokens via Passport | INT | `4.x:routes/api.php:11` (`auth:api`); `4.x:composer.json:30` |
| Reminders: one-time / week / month / year × N, `reminder_outbox`, **email only**, swept hourly | INT | `4.x:app/Models/Contact/Reminder.php:50,111-176`; `4.x:app/Console/Commands/SendReminders.php:30-55`; `4.x:app/Console/Kernel.php:46-47` |
| Stay-in-touch frequency, tasks, activities, calls, conversations, gifts, journal entries, documents, life events, pets | INT (model-level) | `4.x:app/Models/Contact/*.php`, `4.x:app/Models/Journal/*.php` |
| CardDAV/CalDAV, vCard import, JSON/SQL export | Documented but not verified in this pass | `4.x:composer.json:40,48` (sabre/dav); `4.x:app/Models/Account/{ImportJob,ExportJob}.php` |
| Multi-user per account (invitations) | INT (model-level) | `4.x:app/Models/Account/Invitation.php` |
| MCP | Not supported | — |

## 1.4 Data model notes (v6)

- `contacts` — identity is `id` + immutable `uuid` + vault-unique `slug`; `is_me`, `is_partial` ("came from a mention and is not filled in yet"), `last_interaction_at`, `vcard` blob kept whole for merge. Everything else (phones, emails, birthdays, free text) lives in `field_values` keyed by template `fields`.
- `relationship_types` — `role_a`/`role_b`, `is_symmetric`, `system_behavior`; `relationships` — `contact_a_id`, `contact_b_id`, `status`, `started_on`, `ended_on`, `notes`. One row per relationship, direction encoded by the type (no mirrored duplicate rows as in 4.x).
- `reminders` (rule) — polymorphic `remindable`, `source` manual|field_value, `cadence`, `frequency_interval`, `time_of_day`, frozen `timezone`, `schedule_revision`, `is_active`, `inactive_reason`.
- `reminder_occurrences` (deadline) — `local_date`, `generation_key` (unique with reminder → idempotent generation), `scheduled_for` (UTC), `notifications_created_at`, `notified_at`, `answer`, `cancelled_at/reason`.
- `notifications` (delivery) — per channel, `scheduled_for`, `held_until`, `sent_at`, `delivered_at`, `failed_at`, `attempts`, `digest_id`; unique `(notifiable, channel, user)`.
- `notification_channels` — per account/channel, destination proof (hashed code), `consecutive_failures`, `disabled_reason`.
- `possession_loans` — object lending, with `deposit_amount decimal(12,2)` + `deposit_currency`; not a money-debt model.

## 1.5 Reliability of reminders (scenario I)

All reminder state is in the database: occurrences are pre-generated up to 90 days ahead (`GenerateDueReminderOccurrences`, daily, `routes/console.php:51`) with a unique `(reminder_id, generation_key)`; delivery is a sweep `scheduled_for <= now() AND notifications_created_at IS NULL` (`app/Models/ReminderOccurrence.php:202-208`) every five minutes, guarded by `ShouldBeUnique` (`app/Jobs/DeliverDueNotifications.php`). A restart therefore loses nothing by design; overdue occurrences are picked up at the next sweep. **Not tested** — would need a run with the cron/queue containers stopped and restarted. Requires both a scheduler process and a queue worker.

## 1.6 License and reuse analysis

- **Fact:** `composer.json` `"license": "AGPL-3.0-or-later"`; `LICENSE.md` is AGPL v3 text; `REUSE.toml` annotates files `AGPL-3.0-or-later`; source headers carry the SPDX tag (`routes/console.php:6-7`). 4.x declares `"license": "AGPL"` (`4.x:composer.json:10`).
- **Reuse code / fork:** any derivative (including PHP classes copied into our backend) must be AGPL, and network users must be offered the source. A fork would make our whole backend AGPL if combined into one program. Not compatible with keeping license freedom for our own platform; also PHP/Laravel may not be our stack.
- **Use as external service (API-level integration):** running unmodified Monica in its own container and calling its HTTP API/MCP does not, on the common reading of AGPL, extend copyleft to our separately-running backend. (Assumption — not legal advice.) If we modify Monica itself, those modifications must be published to its users.
- **Reuse ideas:** unrestricted (ideas and schema concepts are not copyrightable expression; do not copy code or the extensive migration comments verbatim).

**Recommendation:** reuse ideas; at most integrate as an optional external service; do not fork.

## 1.7 KEY QUESTION — Monica as the people subsystem vs a native `Person` table

Costs of putting Monica (v6) behind our unified backend:

1. **Identity duplication.** Every obligation, transaction and follow-up in our schema needs a stable person key. We would store Monica `contact.uuid` as a foreign reference with no referential integrity, and still need a local cache (name, aliases) to resolve "my brother" offline/quickly. That local cache *is* a Person table.
2. **Sync.** v6 has no outbound webhooks; change detection would be polling the API or CardDAV sync tokens (`app/Http/Dav/CollectionChanges.php`). Merge (`MergeContacts`), soft delete/trash and vault moves all change identity semantics we would need to mirror.
3. **Auth.** A second credential domain (Sanctum key or OAuth client) and rate limit (60 req/min per user, shared with CardDAV — ROADMAP "Numbers" table) on a hot path (every natural-language capture resolves a person).
4. **Operational weight.** Three extra PHP containers (app, queue, cron) + MariaDB for a feature we mostly need as one table plus aliases and relationships.
5. **Stability.** The only API-complete line is a preview; 4.x's API is complete but frozen/EOL; 5.x has no usable API.
6. **Model mismatch.** "My brother"/"my mom" resolution needs relationship-to-me; v6 supports this (`is_me` contact + directed relationship types), but the Me contact "has no screen that creates it" (ROADMAP D10).

Benefit: a polished UI for rich contact pages, CardDAV phone sync, and life-event timeline — none of which are on our critical path (scenarios B, C, H, I, J need only person identity + aliases + relationship-to-me).

**Conclusion:** native `Person` table in our own schema. Keep an `external_ref` column (source, external uuid, vCard UID) so a Monica/CardDAV importer can be added later without schema change.

**Domain ideas worth borrowing (ideas, not code):**

- Rule → Occurrence → Notification three-table pipeline with idempotent `generation_key`, frozen timezone on the rule, `schedule_revision`, and explicit cancel/inactive reasons — a strong base for our follow-up engine (we add: daily cadence and a *stop condition* bound to obligation state).
- Per-channel `notification_channels` with destination proof, consecutive-failure auto-disable, and `held_until` for quiet hours/digests.
- Occurrence "answer" (`remembered`/`forgotten`) as an explicit user acknowledgement distinct from delivery.
- Directed relationship types (`role_a`/`role_b`, `is_symmetric`) with one row per relationship, status and date range.
- `is_me` contact and `is_partial` contacts created from a mention (exactly our "identify the person from a sentence" flow), plus a `contacts/resolve` endpoint.
- `last_interaction_at` rollup + `contact_rhythms` (keep-in-touch interval with snooze).
- One action layer exposed three ways (web, JSON API, MCP tools) so AI is an optional client, never in the core path.
- 4.x/5.x debt vocabulary (`in_debt`, loaner/loanee) as a cautionary example: a status flag without a payment ledger cannot answer "how much is still owed".

## 1.8 Maturity observations

- **Tests:** 1,596 `*Test.php` files on `main` (`tests/Feature`, `tests/Unit`), plus `tests/Js`; CI matrix across four databases (`.github/workflows/tests.yml:75-88`), static analysis (`static.yml`, `phpstan.neon`), semantic PR titles, release and Docker workflows. Not run here.
- **Churn:** 787 commits in 4.5 months, mostly two authors (Regis Freyd 482, Alexis Saettler 226); schema still moving (migrations dated up to 2026-12-17). `specs/` and `.specify/`/`.claude/` directories indicate spec-driven, AI-assisted development at high velocity.
- **Release cadence:** v4.1.2 → 2024-05; 5.0 betas 2023-06 → 2025-04 (never GA); 6.0 previews 2026-11-24, then two more within a month.
- **Hosted-first features in the tree:** Stripe billing, support desk, changelog voting, testimonials, marketplace — extra surface for a self-hoster (mostly gated by `MONICA_SELF_HOSTED` / flags).
- **Risk:** the project has now twice abandoned a line mid-flight (4.x → 5.x beta → 6.0 preview with a new data model). API/schema stability for an integrator is unproven.

## 1.9 Scenario assessment (Monica)

| Scenario | v6 preview | 4.x | Notes |
| --- | --- | --- | --- |
| B — "pay my brother at month-end", amount later | Custom development. Person + a one-off reminder on the contact works out of the box; there is no commitment/obligation entity to carry an amount | Partially: a debt row (`in_debt=yes`) requires an amount at creation (column not nullable, `create_money_table.php:21`); reminder separate and unlinked | Person resolution ("brother") via relationships exists in both |
| C — lent S/500, repayments 200 + 100 → 200 outstanding, follow-up until settled | **Not supported** (no money model) | **Not supported** for partials (single amount + status; user must edit the amount by hand); no follow-up linked to status | 5.x: boolean `settled` only |
| H — "what does my brother owe me / all I owe and am owed" by person | Not supported | Partially: `GET /contacts/{id}/debts` and `GET /debts` return rows (`4.x:routes/api.php:108-109`); net totals must be summed client-side; PEN currency availability unknown | |
| I — restart recovery of reminders | Supported by design (DB-persisted occurrences + sweep), not tested | Supported by design (`reminder_outbox` + hourly sweep), not tested | Both need cron |
| J — works with no LLM | Yes (code read) | Yes | AI is only an external MCP client in v6 |

## 1.10 Scores (Monica; scored on v6 preview unless stated)

| Dimension | Score | Justification |
| --- | --- | --- |
| Personal memory & retrieval | 3 | Rich contact pages, life events, knowledge notes, DB full-text search; people-centric, not a general capture inbox; unverified at runtime. |
| Task & obligation management | 1 | No task or obligation entity in v6 (4.x has simple contact tasks). |
| Conditional follow-up engine | 2 | Solid rule/occurrence/notification pipeline, but no daily cadence and no "until condition" semantics. |
| Financial obligations & partial payments | 0 | v6 has none; 4.x/5.x have a flag-only debt with no payment ledger (would be 1). |
| People & relationships | 4 | Best-in-class model (directed types, groups, Me contact, partial contacts, merge, CardDAV); preview status keeps it from 5. |
| API & extensibility | 4 | Broad JSON API, OpenAPI, scoped keys, OAuth, first-party MCP; no outbound webhooks; preview-stage stability. |
| Linux/Docker deployment | 3 | Four Dockerfiles and ghcr images; shipped compose is a dev setup; needs app + queue + cron + DB; not run here. |
| Reliability & data integrity | 3 | FK constraints, idempotent generation keys, soft deletes/trash, snapshots, 4-DB CI — but preview churn and untested by us. |
| Resource efficiency | 3 | PHP + MariaDB/SQLite, DB queue (no Redis required); three PHP processes; footprint unmeasured. |
| License & reuse compatibility | 2 | AGPL-3.0-or-later: fine as an external service, restrictive for fork/code reuse. |

## 1.11 Open questions (Monica)

1. What do the official Docker Hub `monica` image tags currently point at (4.x vs 6 preview)? Not checkable offline.
2. When (if) will 6.0 go GA, and is the API frozen before then?
3. Measured RAM/CPU of app+queue+cron+MariaDB on a home server — needs a run.
4. Does Telegram delivery work on the published image given the package is not in `require`? (Branch `2026-11-25-docker-notification-packages` suggests this is being addressed.)
5. Fidelity of the Monica 4 → 6 import for debts/tasks (which have no v6 equivalent) — unknown.

---

# Part 2 — Kindred

## 2.1 Identification

"Kindred" was located by web search. Candidates:

| Candidate | What it is | Plausibility |
| --- | --- | --- |
| **pike00/Kindred** | "Self-hosted personal CRM — contacts, interactions, reminders, gifts, debts, and journaling with CardDAV sync and full-text search"; FastAPI + React + PostgreSQL + Meilisearch; site withkindred.app | **Most plausible — confidence ~85%.** Name matches exactly, is a self-hosted personal relationship manager, and has the debts feature relevant to this brief. |
| Shaburanigdu/contact-catalog | Also branded "Kindred - personal CRM"; Next.js + Prisma + PostgreSQL/pgvector + Ollama semantic search; MIT `LICENSE`; 44 commits, single author, 2026-01-23 → 2026-11-24 | Alternate (~10%). Small hobby project, AI search-centric. Cloned but not analysed in depth. |
| Kin-CRM (ock666/Kin-CRM), Kith (bashar-qassis/kith) | Similar names, different projects | Unlikely to be what was meant. |

The remainder of Part 2 is about **pike00/Kindred**. If the original reference meant a different project, this section does not apply.

## 2.2 Summary verdict

A young (first commit 2026-04-09), very fast-moving, essentially single-maintainer project (heavily AI-assisted: 294 of 964 commits authored as "claude") with a pragmatic, modern, API-first stack close to what we might build ourselves (FastAPI/SQLModel/PostgreSQL/arq). It is the **only project in this workstream with a debt-payment table** (`debt_payment`) and a daily reminder frequency. But: (a) it is **source-available under Elastic License 2.0, not open source** (it was MIT until 2026-05-23); (b) the payment ledger is read-only through the API — no endpoint creates a payment; (c) reminders are not linked to debts, and scheduling uses naive 30/365-day deltas; (d) notifications go to one configured owner via Apprise.

**Verdict:** do not fork or copy code. Valuable as a reference for an API-first personal CRM in Python and as confirmation that a `Debt` + `DebtPayment` shape is the minimum viable money model. Could be run as an external service, but that would duplicate our own core.

## 2.3 Architecture

- **Backend:** Python, FastAPI, SQLModel/SQLAlchemy, Alembic (73 revisions in `backend/app/alembic/versions`), psycopg → PostgreSQL only (`backend/pyproject.toml:7-18`). Derived from the FastAPI full-stack template (earlier `LICENSE` at commit `a437596`).
- **API:** 196 route decorators across 38 route modules in `backend/app/api/routes/` (contacts, relationships, interactions, notes, reminders, gifts, debts, life_events, tags, custom_fields, organizations, pets, saved_filters, search, graph, calendar/ical, import_export, webhooks, api_keys, voice_captures, transcribe…). FastAPI generates OpenAPI; a generated TS client is in `frontend/src/client/*.gen.ts`, a Python SDK in `sdk/`, Bruno collection in `api/kindred`.
- **Auth:** OAuth2 password bearer JWT, hashed API keys with expiry/revocation, optional OIDC (`backend/app/api/deps.py:23,90-97,176`; `backend/app/core/{api_keys,oidc}.py`).
- **Worker/scheduler:** arq on Redis (`compose.yml:101-105`); cron jobs `check_reminders` every 30 min, `check_cadences` hourly, `poll_email_accounts` 3×/day (`backend/app/worker.py:358-361`).
- **Notifications:** Apprise (`backend/app/worker.py:9,31`) — any Apprise URL (Telegram, email, ntfy, …) by configuration.
- **Search:** Meilisearch (`backend/app/search.py`, `compose.yml:146-147`).
- **CardDAV:** embedded Radicale with custom storage/auth (`backend/app/carddav/`).
- **Optional AI:** Whisper transcription service and an OpenAI-compatible LLM for voice-capture analysis, off unless `VOICE_LLM_BASE_URL` is set (`backend/app/core/config.py:156-160`).
- **Frontend:** React/Vite SPA (`frontend/`).
- **Deployment:** `compose.yml` services: migrate, backend, frontend, db (postgres:18-alpine), worker, redis:7-alpine, meilisearch v1.60.0, whisper.

```mermaid
flowchart LR
  SPA[React SPA] --> API
  SDK[Python SDK / API keys] --> API
  Phone[CardDAV clients] --> RAD[Embedded Radicale]
  Inb[Twilio / generic inbound webhooks] --> API
  subgraph Backend[FastAPI backend]
    API[/REST API + OpenAPI/]
    RAD
  end
  API --> PG[(PostgreSQL 18)]
  API --> MS[(Meilisearch)]
  API -. optional .-> WH[Whisper service]
  API -. optional .-> LLM[OpenAI-compatible LLM]
  W[arq worker: check_reminders 30 min, check_cadences hourly, email poll] --> PG
  W --> R[(Redis)]
  W --> AP[Apprise: Telegram, email, ntfy, ...]
```

## 2.4 Capability table (pike00/Kindred)

| Capability | Class | Evidence |
| --- | --- | --- |
| Contacts (soft delete, source, stage, cadence target days, do-not-contact) | INT | `backend/app/models.py:801` (`Contact`), `:713`, `:468-475` (`ContactSource`) |
| Relationships (free-string `relationship_type`, notes, inverse map) | INT | `backend/app/models.py:1418-1445`, `:1367` (`InverseRelationshipMap`); `backend/app/api/routes/relationships.py:24-129` |
| Interactions (channels, attendees) | INT | `backend/app/models.py:385,1740-1758`; `routes/interactions.py` |
| Notes with mentions | INT | `backend/app/models.py:2389-2407`; `routes/notes.py` |
| Reminders: `once/daily/weekly/monthly/yearly`, optional contact, snooze with history, dismiss, retry with backoff | INT | `backend/app/models.py:408-413,1837-1965`; `backend/app/api/routes/reminders.py:44-397`; `backend/app/worker.py:86-210` |
| Reminder recurrence accuracy | Partially implemented — monthly = +30 days, yearly = +365 days from send time (drifts) | `backend/app/worker.py` `delta_map` in `_check_reminders` |
| Reminder "until condition is met" | Not supported — recurring reminders repeat until manually deactivated; no link to `Debt` | `Reminder` has no debt FK (`models.py:1912-1965`) |
| Delivery channels | Requires configuration — Apprise URLs; single notification owner | `backend/app/worker.py:31-50` (`_get_apprise`, `_notification_owner_id`) |
| Keep-in-touch cadence alerts | INT | `backend/app/worker.py:211-300` (`check_cadences`) |
| Tasks | Not supported (no task model) | `grep '^class .*table=True' backend/app/models.py` |
| Life events, gifts, pets, organizations, media recommendations, custom fields, tags, saved filters, kanban stages | INT | `backend/app/models.py:2097,2317,1530,1266,2522,1605-1656,509,241,934` |
| **Debts:** `direction` (`i_owe`/`they_owe`), `amount` (float, >0, required), `currency` (ISO-4217 string, default USD), `reason`, `is_settled`, `settled_at`, per contact | INT | `backend/app/models.py:454-456,2156-2230`; `backend/app/api/routes/debts.py:31-129` |
| **Partial payments:** `debt_payment` table (`debt_id`, `amount`, `paid_at`, `note`); `paid_amount` = sum of payments; auto-settled when paid ≥ amount | **Partially implemented** — table, migration backfill and read-side computation exist, but **no API route creates a payment** (`DebtPaymentCreate` is defined and unused; grep finds `DebtPayment` only in `models.py`, the read paths of `debts.py`, and the migration) | `backend/app/models.py:2232-2270`; `backend/app/api/routes/debts.py:45-56,98-105`; `backend/app/alembic/versions/f6a7b8c9d0e1_add_debt_payment_table.py:22-50` |
| Debt totals grouped by person / global "I owe vs owed" | Not supported — only `GET /debts/contact/{contact_id}` | `backend/app/api/routes/debts.py:31` |
| Money precision | Risk — `float` amounts, not decimal/minor units | `backend/app/models.py:2160,2243` |
| REST API + OpenAPI | INT | 196 routes; generated client `frontend/src/client/schemas.gen.ts` |
| API keys / JWT / OIDC | INT | `backend/app/api/deps.py:90-97,176`; `routes/api_keys.py:48-104` |
| Webhooks | Partially implemented — **inbound** only (Twilio, generic) with idempotent delivery log; no outbound events | `backend/app/api/routes/webhooks.py:267,603,80-117` |
| MCP server | Not supported (only a `.playwright-mcp/` gitignore mention) | `CHANGELOG.md:1395` |
| Import/export: vCard, CSV, JSON; CardDAV; iCal feeds | INT | `backend/app/api/routes/import_export.py:55-505`; `backend/app/carddav/`; `routes/ical.py` |
| Multi-user with contact/tag sharing | INT | `backend/app/models.py:564,602` (`TagShare`, `AllContactsShare`); `routes/contact_shares.py` |
| Works with no LLM | INT — LLM config empty by default; core CRUD/reminders independent | `backend/app/core/config.py:157-159` |
| Restart recovery of reminders | INT by design — state in PostgreSQL (`remind_at`, `next_delivery_at`, `delivery_attempts`), cron sweep picks up overdue rows; Redis only holds a 300 s claim lock | `backend/app/worker.py:68-76,86-104` |
| Docker deployment | INT | `compose.yml`, `Dockerfile.prod`, `backend/Dockerfile` |

## 2.5 License and reuse analysis

- **Fact:** `LICENSE` is **Elastic License 2.0**, licensor "Will Pike" (`LICENSE` Definitions section). History: MIT at `a437596` (2026-05-06) → ELv2 at `1421ea1` (2026-05-23) → upstream MIT attribution section removed at `b9d9269`.
- ELv2 permits use, copying, modification and derivative works, but forbids offering the software as a hosted/managed service to third parties and removing license notices. It is **not OSI open source**. The project website reportedly calls it "open-source" (web search; not verified) — treat as source-available.
- **Reuse code / fork:** legally possible for private self-hosting, but derivatives stay under ELv2 terms; this would bind our platform's licensing and forbid a future hosted offering. Not recommended.
- **Use as external service:** allowed for personal self-hosting.
- **Pre-2026-05-23 snapshot:** commits before `1421ea1` were published under MIT; that grant is generally not revocable for those versions (assumption — not legal advice), but it is an early, immature snapshot (and predates part of the feature set). Not worth building on.
- **Reuse ideas:** fine.

## 2.6 Maturity observations

- Git: 964 commits, first 2026-04-09, last 2026-12-17; all 964 within the last 12 months, 356 in the last 6 months. Monthly: Apr 132, May 427, Jun 55, Jul 25, Aug 177, Sep 29, Oct 90, Nov 25, Dec 4. Authors: Will Pike 507 (+5), "claude" 294 (+4), dependabot 152, jules bot 2 → effectively one human maintainer (bus factor 1).
- 144 tags up to `v0.2.132` — automated patch releases; pre-1.0.
- Tests: 57 backend test files, Playwright e2e directory; CI `test-backend.yml`. Not run here.
- Repo contains maintainer-specific artifacts (`.env.sops`, `.gitea`, `docs/janet-integration`, `docs/handoff`) — it is primarily one person's own deployment made public.
- Recent activity is mostly dependency bumps (last commit: vite bump).

## 2.7 Scenario assessment (Kindred)

| Scenario | Out of the box | Notes |
| --- | --- | --- |
| B — pay brother at month-end, amount later | Partially: contact + reminder works; a `Debt` cannot be created without an amount (`amount: float, gt=0` required) | Custom development for amount-less commitments |
| C — lent S/500, payments 200 + 100 → 200 outstanding, follow-up until settled | Partially implemented: schema supports it and `paid_amount` is computed, but payments cannot be created via the API, `remaining` is not returned, and no reminder stops on settlement | Needs custom endpoints + follow-up linkage; PEN is acceptable as a 3-letter currency string |
| H — owed/owing grouped by person | Not supported (per-contact list only) | Trivial SQL in our own schema |
| I — restart recovery | By design yes (DB state + periodic sweep), not tested | Needs Redis + worker up |
| J — no LLM | Yes (code read) | Whisper/LLM optional |

## 2.8 Scores (pike00/Kindred)

| Dimension | Score | Justification |
| --- | --- | --- |
| Personal memory & retrieval | 3 | Contacts, notes with mentions, interactions, Meilisearch full-text; people-centric; unverified at runtime. |
| Task & obligation management | 1 | No tasks; obligations limited to the debt row. |
| Conditional follow-up engine | 2 | Daily frequency, snooze history, retry/backoff, but naive intervals and no stop-on-condition. |
| Financial obligations & partial payments | 2 | Only project here with a payment table and computed paid amount, but no write path, float money, no aggregation. |
| People & relationships | 3 | Solid contact model, inverse relationship map, sharing; relationship types are free strings. |
| API & extensibility | 3 | Broad REST + OpenAPI + SDK + API keys; inbound webhooks only; no MCP; pre-1.0 API. |
| Linux/Docker deployment | 3 | Complete compose file; five-plus services (Postgres, Redis, Meilisearch, backend, worker, frontend); not run here. |
| Reliability & data integrity | 2 | FK cascades, soft deletes, idempotent webhook log; 8-month-old single-maintainer code, float amounts, untested by us. |
| Resource efficiency | 2 | Meilisearch + Redis + Postgres + optional Whisper is heavy for a home server; unmeasured. |
| License & reuse compatibility | 1 | Elastic License 2.0 (source-available, no hosted offering), changed from MIT once already. |

## 2.9 Open questions (Kindred)

1. Was pike00/Kindred actually the "previously identified" project? (Confidence ~85%.)
2. Is the missing payment-creation endpoint intentional (UI not built yet) or on a branch? Only the default branch was inspected.
3. Can Meilisearch/Whisper be omitted in practice (compose profiles) without errors? Needs a run.
4. Actual memory footprint of the full stack — needs a run.

---

# Part 3 — Cross-cutting conclusions for the architecture report

**Facts**

- No inspected line of Monica models partial repayments; 4.x and 5.x store a single amount with a status flag; 6.0 preview has no money debts at all.
- Kindred (pike00) has `debt` + `debt_payment` tables but no API to write payments and no reminder linkage.
- Both projects persist reminder state in the DB and deliver by periodic sweep (restart-safe by design; untested).
- Monica 6 ships a first-party MCP server and OpenAPI; Kindred has neither MCP nor outbound webhooks.
- Licenses: Monica AGPL-3.0-or-later; Kindred Elastic License 2.0 (not open source).

**Assumptions**

- AGPL does not reach a separate program that only calls Monica's HTTP API.
- "Kindred" refers to pike00/Kindred.

**Recommendations**

1. Own the `Person`, `Relationship`, `Obligation`, `Transaction` and `FollowUpPolicy` tables natively; neither project can be the source of truth for scenarios B, C, H.
2. Borrow Monica 6's reminder pipeline shape (rule → occurrence → per-channel notification, idempotent keys, frozen timezone, explicit cancel reasons, channel proof/auto-disable) and add a condition-bound stop rule and daily cadence.
3. Borrow directed relationship types and the Me/partial-contact concepts for natural-language person resolution.
4. Use a ledger (`amount` in integer minor units + currency; outstanding = principal − Σ payments) — the gap in every project reviewed here; avoid Kindred's float amounts.
5. Keep an `external_ref` on Person and plan vCard/CardDAV import; a Monica importer is optional and low priority.
6. Rejected: forking Monica (AGPL, PHP, unstable preview, no money model); forking Kindred (ELv2, bus factor 1, 8 months old); running Monica as the people microservice (sync/auth/duplication cost exceeds the value of one table).
