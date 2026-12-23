# 08 — Personal Management System, Dotstell, offPIM

Workstream: "unified personal management" candidates. Static analysis of local clones on 2026-12-22.
Nothing was executed (no Docker daemon, no PHP/MariaDB/Supabase runtime), so **no capability is classified "Implemented and verified"**. Paths are relative to each repo root.

Legend for classifications: *Implemented but not tested (code read)* = INT; *Documented but not verified* = DOC; *Partially implemented* = PART; *Requires configuration* = CONF; *Requires custom development* = CUSTOM; *Not supported* = NO; *Unknown* = UNK.

| Repo | HEAD date | Commits | Stack | License | One-line verdict |
|---|---|---|---|---|---|
| Volmarg/personal-management-system (+ `-front`) | 2026-12-21 | 1429 backend / 479 frontend | PHP 8.4, Symfony 7, Doctrine ORM 2, MariaDB; Vue 3 + Vite SPA | MIT | Broad, actively maintained single-user CRUD suite with a JWT JSON API; its "money owed" is a flat row, not a ledger; reminders are one-shot and delivered once a day to Discord. Reuse ideas, not the core. |
| dotstell/dotstell | 2026-12-01 | 714 | Next.js 16 / React 19, Supabase (Postgres + pgvector + RLS), Tauri shell | AGPL-3.0 | Five-month-old notes/bookmarks/tasks/people knowledge app. No money, no server scheduler, reminders are a browser notification. Not a foundation. |
| lybekk/offPIM | 2026-07-30 (prior: 2021-10) | 294 | Vue 2 + Vuetify, PouchDB (CouchDB sync), Electron / Capacitor | MIT | Client-only offline PIM, declared "not under active development" by its author. Reuse nothing but the offline-sync idea. |

---

# Part 1 — Personal Management System (PMS)

## 1.1 Summary verdict

**Facts**

- PMS is now a two-repo product: a stateless JSON backend (this repo) and a Vue 3 SPA in `Volmarg/personal-management-system-front` (cloned for inspection; 479 commits, HEAD 2026-12-21, MIT, Vite + Pinia + Tailwind per its `package.json`). The backend README points to it (`README.md:13`).
- Backend: PHP `^8.4`, Symfony `7.*`, Doctrine ORM `^2.20`, `lexik/jwt-authentication-bundle` (`composer.json:19-66`). 242 `#[Route]` attributes under `src/Action/`, all returning `JsonResponse`.
- Auth is real JWT: `json_login` on `/login`, stateless `main` firewall with a custom authenticator, everything except a handful of public paths requires `IS_AUTHENTICATED_FULLY` (`config/packages/security.yaml:14-43`).
- The debt feature is one table, `my_payment_owed`, with `target` as a free-text string and a single mutable `amount` (`src/Entity/Modules/Payments/MyPaymentsOwed.php:18-37`). There is no repayment, transaction or history table anywhere in `src/Entity/`.
- Reminders exist only for calendar schedules, as explicit one-shot datetime rows with a `processed` flag (`src/Entity/Modules/Schedules/MyScheduleReminder.php:20-34`).
- No tests directory, no `phpunit.xml`, no `.github/` directory (the `github/` folder holds screenshots only).

**Recommendation:** do not fork PMS as the platform core (Architecture A). Its obligation, ledger and follow-up layers would all have to be written from scratch inside a PHP codebase with no test suite. It is useful as (a) a catalogue of personal-admin modules and field choices, and (b) evidence of what a single maintainer needed over seven years of daily use.

## 1.2 Architecture

```mermaid
flowchart LR
  subgraph Client
    SPA[Vue 3 SPA<br/>personal-management-system-front]
    EXT[External app<br/>Bearer JWT]
  end
  subgraph Docker compose
    NGINX[nginx :8002]
    FPM[php-fpm 8.4<br/>Symfony 7 Actions<br/>+ system cron]
    DB[(MariaDB 11.5)]
    MAIL[mailpit - dev SMTP]
    ADM[adminer]
  end
  SPA --> NGINX
  EXT --> NGINX
  NGINX --> FPM
  FPM --> DB
  FPM -- uploads --> FS[(public/upload on bind mount)]
  FPM -- cron: schedules:send-reminders --> DISCORD[Discord webhook]
  FPM -- cron: transfer-schedules --> NPL[Notifier Proxy Logger<br/>separate project]
  FPM -- cron: make-backup --> BK[(/backup/pms)]
```

| Layer | Finding | Evidence |
|---|---|---|
| HTTP | One controller class per resource in `src/Action/Modules/<Module>/…Action.php`; routes loaded by attribute scan | `config/routes/attributes.yaml`; e.g. `src/Action/Modules/Payments/MyPaymentsOwedAction.php:21` |
| Domain logic | Thin. Controllers read a JSON body, set entity fields, flush. A few services under `src/Services/Module/` | `MyPaymentsOwedAction::createOrUpdate` `:106-131` |
| Persistence | Doctrine entities under `src/Entity/Modules/`; 33 hand/auto-generated SQL migrations 2019-07 → 2026-08 | `src/Migrations/` |
| Auth | Lexik JWT, RSA key pair generated at boot, TTL 3600 s, token accepted from `Authorization: Bearer` header and from a `?token=` query parameter | `config/packages/lexik_jwt_authentication.yaml:1-10`; `config/services.yaml:21`; `src/Services/Security/JwtAuthenticationService.php:46-47` |
| Long-lived tokens | Console command to mint a token for a user, with a `--non-expiring` option | `src/Command/Security/GenerateInternalJwtTokenCommand.php:20-34` |
| Workers | None. No Symfony Messenger, no queue (not in `composer.json`) | `composer.json:19-66` |
| Scheduler | System `cron` inside the php-fpm container (`service cron start`) running console commands | `docker/php-fpm/entrypoint.bash:100`; `docker/php-fpm/crontab/pms`, `crontab/pms-pi` |
| Notifications | Discord webhook directly; mail/Discord through the author's separate "Notifier Proxy Logger" service | `src/Command/Module/Schedules/SendRemindersCommand.php:119-123`; `src/Services/External/NotifierProxyLoggerService.php:61,90` |
| Search | Note titles, plus uploaded file names and file tags | `src/Action/Modules/System/SearchAction.php:50-51,129` |
| Tenancy | Module tables have no user foreign key; one shared dataset per instance | all entities in `src/Entity/Modules/` |
| Deployment | `docker-compose.yml`: mariadb, nginx, php-fpm (built locally), adminer, mailpit. `docker-compose-pi.yml`: arm32v7 images | `docker-compose.yml:3-66`; `docker-compose-pi.yml:4,18` |

Deployment details worth knowing:

- The repo is bind-mounted into the container and `composer install` plus `doctrine:migrations:migrate` run on every container start (`docker/php-fpm/entrypoint.bash:107,130`), so first boot needs outbound network and a writable checkout.
- php-fpm is pinned to `pm = static`, `pm.max_children = 6` (`docker/php-fpm/fpm-pool.conf`). Actual memory footprint is **unknown** (would need a running stack).
- The default crontab installed in the image contains **only** the recurring-payments job (`docker/php-fpm/crontab/pms:5`). The reminder job appears only in the Pi crontab, once a day at 00:00 (`docker/php-fpm/crontab/pms-pi:6`). On the standard compose file, schedule reminders are therefore not sent unless the operator adds the cron line.

## 1.3 Capability table

| Capability | Class. | Evidence / note |
|---|---|---|
| JSON REST API over all modules | INT | 242 routes in `src/Action/`; CRUD pattern `POST ""`, `GET /all`, `PATCH /{id}`, `DELETE /{id}` |
| JWT auth for external apps | INT | `security.yaml:14-29`; `GenerateInternalJwtTokenCommand` |
| OpenAPI / API docs | NO | no nelmio/api-platform in `composer.json`; no spec file in repo |
| Money owed (to me / by me) | INT | `MyPaymentsOwed.php`; `MyPaymentsOwedAction.php` |
| Partial repayments / balance from transactions | NO | no such entity; amount is overwritten on PATCH (`MyPaymentsOwedAction.php:123`) |
| Owed-money history | PART | "historical" report is just soft-deleted rows (`src/Repository/Modules/Reports/ReportsRepository.php:179-191`) |
| Link debt to a contact | NO | `target` is `string(255)`, no relation (`MyPaymentsOwed.php:18-19`) |
| Monthly payments, income, bills + items | INT | `MyPaymentsMonthly`, `MyPaymentsIncome`, `MyPaymentsBills`, `MyPaymentsBillsItems` |
| Recurring monthly payments | INT | hourly cron inserts current-month rows, de-duplicated by hash (`src/Command/Crons/CronAddRecurringPaymentsCommand.php:20,101-117`) |
| Bank-statement import profiles / filter rules | INT | `src/Entity/Modules/Payments/Monthly/Import/` (not examined in depth) |
| Goals with money collected | INT | `MyGoalsPayments.php:24-28` (`moneyGoal`, `moneyCollected` integers, `deadline` date) |
| Todo lists with sub-elements | INT | `MyTodo.php`, `MyTodoElement.php` |
| Todo deadlines / due dates | NO | `MyTodo` has name, description, completed, displayOnDashboard, module — no date column (`MyTodo.php:29-54`) |
| Issues ("pending cases") with contact log and progress log | INT | `MyIssue.php`, `MyIssueContact.php`, `MyIssueProgress.php` |
| Marking an issue resolved | UNK | column `resolved` exists (`MyIssue.php:33`) but `setResolved` has no caller in `src/`; `MyIssuesAction::createOrUpdate` (`:99-115`) does not set it. Needs runtime check against the frontend |
| Notes + categories | INT | `MyNotes.php`, `MyNotesCategories.php` |
| Contacts, types, groups | INT | `MyContact.php` (contact channels stored as a LONGTEXT JSON blob, `:24-25`), `MyContactType`, `MyContactGroup` |
| Calendar schedules | INT | `MySchedule.php:23-48` |
| Schedule reminders | PART | one-shot rows only; query selects unprocessed reminders with date ≤ today (`MyScheduleRepository.php:83-117`) |
| Recurring / "until done" reminders | NO | no recurrence or policy fields on `MySchedule` or `MyScheduleReminder` |
| Reminder delivery — Discord | CONF | webhook URL in notification settings; `SendRemindersCommand.php:107-126` |
| Reminder delivery — email | CONF | only via the external Notifier Proxy Logger (`CronTransferSchedulesToNotifierProxyLoggerCommand.php:23-28,119-133`) |
| Telegram / WhatsApp / push | NO | no such integration in `src/Services/External/` |
| In-app "notifications" | INT | computed on request from schedules in the next 60 days (`src/Action/Modules/System/NotificationAction.php:43-70`) |
| File/image/video storage, attach files to records | INT | `StorageFile`, `StorageFile2Module` polymorphic link (`StorageFile2Module.php:16-34`) |
| Passwords (encrypted at rest) | INT | `#[Encrypted]` via `specshaper/encrypt-bundle` (`MyPasswords.php:27`) |
| Health, Job (afterhours/holidays), Travel ideas, Shopping plans, Achievements | INT | entities present under `src/Entity/Modules/` (not examined in depth) |
| Reports (payments per type/total, top payments, savings, historical owed) | INT | `src/Action/Modules/Reports/` |
| Full-text / semantic search | NO | title match + file tags only (`SearchAction.php`) |
| DB and file backups | CONF | `cron:make-backup`, `cron:make-config-backup` (`crontab/pms-pi:10-18`) |
| Multi-user data separation | NO | no owner column on module tables |
| Automated tests / CI | NO | no `tests/`, no workflows |
| AI / natural-language capture | NO | none in backend; satisfies "no LLM needed" trivially |

## 1.4 Data model notes

**Money owed — the complete definition** (`src/Entity/Modules/Payments/MyPaymentsOwed.php`):

```php
#[ORM\Table(name: 'my_payment_owed')]
#[ORM\Column(type: 'string', length: 255)]  private $target;
#[ORM\Column(type: 'boolean')]              private $deleted = 0;
#[ORM\Column(type: 'string', length: 255)]  private $information;
#[ORM\Column(type: 'date', nullable: true)] private $date;
#[ORM\Column(type: 'float')]                private $amount;
#[ORM\Column(type: 'boolean')]              private $owedByMe = 0;
#[ORM\Column(type: 'string', length: 255)]  private $currency = "PLN";
```

- A flat row. A partial repayment can only be recorded by editing `amount` down, which destroys the original amount and leaves no trace.
- Settling = soft delete; the "historically owed" report is `WHERE mpo.deleted = 1` (`ReportsRepository.php:184`). A mistaken entry that was deleted is indistinguishable from a repaid debt.
- The write path casts the amount to integer: `$owedEntry->setAmount((int)$amount);` (`MyPaymentsOwedAction.php:123`), so 500.50 is stored as 500 despite the float column.
- `date` is a single date with no stated meaning (lent on / due on); no status, no due date separate from creation date, no link to `MyContact`.

**Money typing across the schema:** four `float` columns (owed amount, income amount, monthly payment money, recurring payment money), integers for bill amounts and goals, zero `decimal` columns (grep over `src/Entity`). Currency is a free string on owed/income only; monthly payments carry no currency.

**Issues — closest analogue to "obligation with follow-up attempts":**

```php
// MyIssue.php
#[ORM\Column(type: 'boolean')] private $resolved = false;
#[ORM\Column(type: 'string')]  private ?string $name;
#[ORM\Column(type: 'text')]    private ?string $information;
#[ORM\OneToMany(... MyIssueContact::class)]  // ordered by date DESC
#[ORM\OneToMany(... MyIssueProgress::class)] // ordered by date DESC
#[ORM\OneToOne(targetEntity: MyTodo::class, cascade: ['persist','remove'])] private ?MyTodo $todo;

// MyIssueContact.php  — one row per communication attempt
information text NULL, icon text NULL, date datetime, deleted bool, myIssue ManyToOne

// MyIssueProgress.php — one row per progress note
information text NULL, date datetime, deleted bool, myIssue ManyToOne
```

This is a good *shape* for scenario D (a case, a dated log of contact attempts, a dated log of progress, an attached checklist, attachable files via `StorageFile2Module`). It lacks everything that makes it an obligation: no counterparty relation, no due date, no reminder link, no amount, and the contact log is free text plus an icon rather than channel/outcome fields.

**Reminders:**

```php
// MyScheduleReminder.php
#[UniqueConstraint(name: 'unique_record', columns: ['schedule_id', 'date'])]
schedule ManyToOne(MySchedule) NOT NULL, deleted bool, date datetime, processed bool = false
```

The API accepts a comma-separated list of datetimes and reconciles rows (`SchedulesAction::handleReminders` `:139-177`). "Remind me every day" would mean the client pre-generating one row per day. Because the delivery query uses `date <= today AND processed = 0`, a missed cron run is caught up on the next run — a simple and sound restart-recovery property. Two weaknesses: `SendRemindersCommand` marks a reminder processed without checking that the Discord call succeeded (`:85-91`; whether `DiscordService` throws on HTTP failure was not traced), and the whole loop aborts on the first exception (`:93-96`).

**Soft delete** is a per-entity `deleted` boolean (`src/Entity/Trait/SoftDeleteAwareTrait.php:9-10`), filtered manually in each query; there is no `deleted_at` and no audit columns on most tables.

**Cross-module relations** are minimal: Todo ↔ Issue one-to-one, Todo → Module (Goals) (`src/Enum/RelatableModuleEnum.php`), and the polymorphic file link. There is no generic entity-to-entity or entity-to-person link.

## 1.5 License and reuse analysis

- **License:** MIT in both repos (`LICENSE:1-3`, "Copyright (c) 2019-2020 Volmarg Reiso"; `composer.json:10`). No obstacle to forking, copying or commercial use.
- **Reuse code:** low value. The code is PHP/Doctrine CRUD; our stated preference is Python or Go (a fact, not a blocker on its own). The decisive point is that the parts we need — ledger, obligation state, follow-up policy — do not exist to be reused.
- **Fork:** possible but poor fit. Required changes: new obligation + transaction entities and migrations; person relation on debts; decimal money; due dates on todos; a recurrence/until-condition policy engine; a scheduler finer than a daily cron; new delivery adapters; ownership columns if more than one user; a test suite from zero. That is the bulk of our product, built on a single-maintainer codebase we would then have to keep merging with.
- **Use as an external service:** feasible for peripheral modules (passwords, travel, health, file storage) through the JWT API, but there is no OpenAPI spec and no webhooks, so integration would be hand-written and polling-based.
- **Reuse ideas:** yes — the Issue/Contact/Progress triple, the polymorphic file attachment table, the catch-up reminder query, the idempotent recurring-payment insertion, module locking, and the module list itself as a scope checklist.

## 1.6 Maturity observations

- Single maintainer: 1300 + 75 + 21 commits under three spellings of the same author out of 1429; a handful from five others (`git shortlog`).
- Activity by year: 2019: 456, 2020: 330, 2021: 218, 2022–2023: 0, 2024: 59, 2025: 233, 2026: 133. A two-year gap, then a rewrite into API + SPA (tag `v3.0.0`), and steady work since, including a Symfony 7.4 upgrade in 2026-11 and security fixes in 2026-12 (denying execution of uploaded PHP, shell-argument escaping).
- Author's stated position (repository text, `README.md:152`): no guaranteed support; he uses it daily and changes it for his own needs.
- No automated tests or CI at all, on a codebase that stores financial figures.
- Possible defect, unverified: `GenerateInternalJwtTokenCommand.php:57` uses `$input->hasOption(...)`, which in Symfony Console reports whether the option is *defined*, not whether it was passed — so every generated token may be non-expiring. Needs a runtime check.
- An `.opencode/` rules folder and `opencode.json` indicate AI-assisted development is in use.

## 1.7 Scenario assessment

| Scenario | Out of the box | Gap |
|---|---|---|
| A — bill tomorrow, remind daily until paid | No. A schedule with hand-entered reminder dates gives a finite list of one-shot pings; nothing ties them to a "paid" state | Until-done policy, completion link, sub-daily scheduler |
| B — pay brother at month-end, amount later | Partly: an owed row can be created and its amount patched later, but `amount` is required non-empty on create (`MyPaymentsOwedAction.php:116`) and there is no reminder on owed rows | Nullable amount, due date, reminder link |
| C — lent S/500, repayments 200 + 100 → 200 outstanding | No. Only by overwriting the amount; no history, no computed balance | Transaction ledger, settlement rule |
| D — invoice request with daily follow-ups and attempt log | Partly: Issue + IssueContact rows + attached file model the log and the invoice. No follow-up scheduling, no auto-stop | Follow-up engine, structured attempts |
| F/G — permanent memory + retrieval | Partly: notes, files, contacts persist; retrieval is by note title and file name/tag only | Body/full-text search across modules |
| H — owe / owed / waiting, by person and due date | No. `GET /module/payment/owed/all` returns a flat list sorted by date; grouping by free-text `target` would be client-side and there is no due date or "waiting to receive" concept | Aggregated obligations view |
| I — restart recovery | Mostly yes for what exists: state is in MariaDB, cron re-selects unprocessed reminders | Delivery confirmation before marking processed |
| J — no LLM | Yes; there is no AI dependency | — |

## 1.8 Scores (0–5)

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 2 | Many capture modules, but search covers note titles and file names only |
| Task & obligation management | 2 | Checklists and issues exist; no due dates, states or obligation concept |
| Conditional follow-up engine | 1 | One-shot reminder rows on calendar entries, daily cron, no conditions |
| Financial obligations & partial payments | 1 | Flat owed row, float/int amounts, no transactions |
| People & relationships | 2 | Contacts with groups/types; not linked to debts, issues or tasks |
| API & extensibility | 3 | Full JWT JSON API; no OpenAPI, webhooks or plugin system; unverified at runtime |
| Linux/Docker deployment | 3 | Compose files incl. Raspberry Pi; dev-style bind mount, installs dependencies at boot |
| Reliability & data integrity | 2 | No tests or CI; manual soft-delete; money as float; migrations are present |
| Resource efficiency | 3 | PHP-FPM (6 workers) + MariaDB + nginx; targeted at a Pi; not measured |
| License & reuse compatibility | 4 | MIT; held back only by language mismatch and missing core domain |

---

# Part 2 — Dotstell

## 2.1 Summary verdict

A notes-centred "second brain" web app: notes with wikilinks, bookmarks, tasks, people, a link graph, optional bring-your-own-key AI, and a read-only MCP server. First commit 2026-07-10, 714 commits, 427 of them in 2026-08, and only 6 since 2026-11. The three author names in the history are variants of one person's name plus a release bot, so treat it as a single-author project. It has no financial model, no server-side scheduler and no notification channel beyond the browser. Licensed AGPL-3.0. **Not a candidate foundation; a source of UI and data-model ideas for the memory layer only.**

## 2.2 Architecture

```mermaid
flowchart LR
  B[Browser / Tauri window] --> N[Next.js 16 app<br/>route handlers under src/app/api]
  N -- anon key + user session, RLS --> S[(Supabase: Postgres + Auth<br/>pgvector, pgcrypto)]
  B -- user-supplied keys --> AI[OpenAI / Anthropic / Gemini / Groq]
  B -- localhost or @dotstell/agent proxy --> O[Ollama]
  M[MCP client] -- Bearer dst_ token --> N
  N -- security-definer SQL functions mcp_* --> S
```

| Aspect | Finding | Evidence |
|---|---|---|
| Stack | Next.js 16.4, React 19, Supabase JS, Tiptap, reactflow, zustand; vitest | `package.json` |
| Database | Relational Postgres on Supabase, RLS per user on every table; **not a graph DB** | `supabase/schema.sql:10-140` |
| "Knowledge graph" | One edge table with untyped endpoints: `source_id/source_type`, `target_id/target_type` in (`note`,`person`,`bookmark`,`task`), optional `label`; no foreign keys, integrity left to the app | `supabase/schema.sql:127-140` |
| People | `name, role, company, email, phone, avatar_url, tags[], last_interaction` | `supabase/schema.sql:42-55` |
| Tasks | `title, description, status(todo/in_progress/done), priority, due_date, person_id, tags[], embedding` — no recurrence, no reminder fields | `supabase/schema.sql:100-116` |
| Search | Keyword: `ilike` on titles, 5 results per type. Semantic: pgvector cosine functions over 768-dim embeddings, requires an embedding provider | `src/app/api/search/route.ts:17-23`; `supabase/schema.sql:180-185,196-257` |
| Reminders | A React hook fetches `/api/tasks` on page load and raises one browser `Notification` per day per tab for tasks due today/overdue | `src/hooks/useTaskReminders.ts:14-51` |
| Scheduler / workers | None found (no cron, pg_cron or job runner in `src/` or `supabase/`) | grep |
| AI | Optional. Provider switch over ollama / openai / anthropic / gemini / groq; guard returns "No AI provider configured" when unset. Keys are per user, not server settings | `src/lib/ai/client.ts:17-34,67`; `src/lib/ai/providers/` |
| API | Next.js route handlers authenticated by Supabase session (`supabase.auth.getUser()`), i.e. designed for its own frontend. Token-authenticated access exists only through the MCP endpoint, which is read-only | `src/app/api/tasks/route.ts:6-8`; `server.json` ("Read-only access…"); `src/lib/mcp/tools.ts` |
| Deployment | No Dockerfile or compose. Self-hosting = Node server + a Supabase project (hosted or self-hosted). The desktop installers load the hosted site, not a local backend | `docs/DEPLOYMENT.md` (repository text); `src-tauri/tauri.conf.json:16`; `src-tauri/src/` is 28 lines |
| Tests / CI | 31 test files (vitest, PGlite). Workflows cover branch policy, release, agent publish and schema sync; none of them runs the test suite | `.github/workflows/`; grep for vitest/test in workflows returned nothing |

## 2.3 Capability table

| Capability | Class. | Note |
|---|---|---|
| Notes, notebooks, wikilinks/backlinks, trash | INT | `src/app/api/notes/…` |
| Bookmarks with import and metadata fetch | INT | `src/app/api/bookmarks/…` |
| Tasks with due date and person link | INT | `supabase/schema.sql:100-116` |
| People records | INT | flat table, no relationship types between people |
| Typed links between entities | INT | `knowledge_links` |
| Keyword search | INT | titles only |
| Semantic search | CONF | needs an embedding provider and index build |
| AI chat / writing / meeting digests | CONF | per-user provider key or local Ollama |
| Local-only AI | CONF | Ollama; hosted-site users need the `packages/agent` proxy |
| Export / import (Markdown, CSV, JSON) | DOC | `src/app/api/export`, `docs/EXPORT.md`; not run |
| MCP server (read-only) | INT | `src/app/api/mcp/route.ts`, `mcp_*` SQL functions |
| General-purpose write API with token auth | NO | session-cookie routes only |
| Server-side reminders / recurring follow-up | NO | browser notification on page load only |
| Money, debts, payments | NO | no such tables |
| Telegram / WhatsApp / email delivery | NO | — |
| Docker deployment | NO | none provided; CUSTOM to package |
| Fully offline / local-first storage | NO | data lives in Supabase |

## 2.4 License and reuse

- `LICENSE` is the unmodified GNU **AGPL-3.0** text (661 lines); `package.json` has `"private": true` and no license field. This is open source with strong network copyleft: any modified version we expose over a network must have its source offered to its users. Copying code into a differently licensed backend would bind that backend to AGPL.
- Reuse code: no. Fork: no (wrong centre of gravity, and AGPL). External service: unattractive (needs a Supabase stack; write API is session-bound). Reuse ideas: the polymorphic link table, per-row `embedding` + `embedding_model` columns, security-definer functions for scoped token access, and the "schema.sql must equal the sum of migrations" CI check.

## 2.5 Maturity

Version 0.9.2 after five months; burst-style development that has nearly stopped (2 commits in 2026-12). One author. Good in-repo documentation and a meaningful test set, but the tests are not enforced by CI. Hosted-service orientation (Vercel config, hosted MCP URL, desktop shell pointing at the hosted site). Resource needs of a self-hosted Supabase stack were not measured — **unknown**; this would need a trial deployment.

## 2.6 Scenario assessment

| Scenario | Result |
|---|---|
| A | No — a task with a due date and a once-per-day browser popup while the app is open; nothing repeats server-side |
| B | Partly — task linked to a person with a due date; no amount field (free text only) |
| C | No — no money model |
| D | No — no follow-up engine or attempt log; a note could hold a manual log |
| F/G | Yes for notes/bookmarks/people with links; semantic recall needs an AI provider |
| H | No |
| I | Data survives restarts (Postgres); there are no scheduled jobs to recover |
| J | Yes — core CRUD and keyword search work without AI (code read) |

## 2.7 Scores (0–5)

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 3 | Solid notes/links model with keyword and optional vector search; unverified at runtime |
| Task & obligation management | 2 | Basic tasks with status, priority, due date, person |
| Conditional follow-up engine | 0 | Browser-tab notification only |
| Financial obligations & partial payments | 0 | Absent |
| People & relationships | 2 | Flat people table plus generic links; no interaction history |
| API & extensibility | 2 | Session-bound routes; token access is read-only MCP |
| Linux/Docker deployment | 1 | No containers; depends on a Supabase project |
| Reliability & data integrity | 2 | RLS and tests exist; tests not in CI; edges have no foreign keys; five months old |
| Resource efficiency | 2 | Node server plus a full Supabase stack if self-hosted (not measured) |
| License & reuse compatibility | 2 | AGPL-3.0 limits code reuse to an AGPL product |

---

# Part 3 — offPIM

## 3.1 Summary verdict

A browser/Electron/Android single-page app that keeps everything in a local PouchDB database named `vault` and can replicate to a user-supplied CouchDB. No server component of its own. The author states in the README that it "is not under active development" (`README.md:7`). Last tag v0.5.0 on 2020-08-23; after 2021-10 the only activity is four housekeeping commits in 2026-07 (lockfile, removing node-sass, dead links). Built on Vue 2, Vuetify 2, Electron 9 and Capacitor 2, all long out of support. **Effectively abandoned; nothing to reuse beyond the PouchDB↔CouchDB sync pattern as a reference for a future offline PWA.**

## 3.2 Architecture

```mermaid
flowchart LR
  UI[Vue 2 + Vuetify SPA<br/>PWA / Electron / Capacitor Android] --> P[(PouchDB 'vault'<br/>IndexedDB)]
  P <-- optional live sync --> C[(User's CouchDB)]
  UI --> L[lunr index built in the browser]
```

| Aspect | Finding | Evidence |
|---|---|---|
| Storage | `window.db = new PouchDB('vault')` | `src/main.js:17` |
| Sync | `PouchDB.sync(window.db, window.remoteDB, …)` to a CouchDB the user configures | `src/components/app/NavbarActions.vue:209`; `src/components/app/DatabaseConnectionDialog.vue:123` |
| Data model | Schemaless JSON documents; tasks carry `due`, `start`, `status`, `project`, `priority`, `tags`; contacts loosely follow Schema.org; model documented as "Not finalized" | `docs/technical.md` |
| Search | Client-side lunr index | `src/views/Search.vue:133` |
| Export / import | Dump via `allDocs`, re-import document by document | `src/components/settings/LocalDatabase.vue:129`; `LocalDatabaseImport.vue:107` |
| Finances | A store of category constants and a 139-line view; listed by the author as under development | `src/store/modules/finances.js`; `README.md:65` |
| Reminders | None — no Notification API use in `src/` | grep |
| API | None of its own; the only programmatic surface is the CouchDB HTTP API of the sync target | — |
| CI | Electron build and CodeQL workflows; no tests | `.github/workflows/` |
| License | MIT, Copyright (c) 2019 Christoffer Lybekk | `LICENSE` |

## 3.3 Capability table

| Capability | Class. |
|---|---|
| Tasks / projects / notes / contacts / logbook / bookmarks, offline | INT |
| CouchDB sync | CONF |
| Full-text search (client side) | INT |
| JSON export / import | INT |
| Finances, inventory, maps | PART (author: under development) |
| Reminders / notifications | NO |
| Debts, repayments | NO |
| Server API, webhooks, integrations | NO |
| AI | NO (none required) |

## 3.4 Scenarios

A, C, D, H: not supported. B: a task with a due date only. F/G: notes and contacts persist locally and are searchable in the client. I: data is durable in IndexedDB/CouchDB; there is nothing scheduled to recover. J: yes.

## 3.5 Scores (0–5)

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 2 | Local documents with lunr search |
| Task & obligation management | 2 | Tasks with due/status/project |
| Conditional follow-up engine | 0 | No reminders |
| Financial obligations & partial payments | 0 | Finance module unfinished |
| People & relationships | 1 | Contact cards only |
| API & extensibility | 1 | Only CouchDB's own API |
| Linux/Docker deployment | 2 | Static app; CouchDB optional; no compose provided |
| Reliability & data integrity | 1 | No tests, schemaless, end-of-life dependencies |
| Resource efficiency | 4 | Static files plus optional CouchDB |
| License & reuse compatibility | 3 | MIT, but the code is tied to obsolete frameworks |

---

# Cross-cutting conclusions

**Facts**

1. None of the three has a transaction ledger for personal debts. PMS, the only one with a debt feature, stores a single editable number per debt.
2. None has a follow-up policy engine. The best reminder mechanism found is PMS's daily cron over one-shot rows.
3. Only PMS has a token-authenticated read/write API covering its whole domain.
4. Only PMS models a "case with a log of contact attempts" (Issues).

**Recommendations**

- Do not select any of the three as the fork base for Architecture A.
- Carry forward from PMS as design input: Issue/Contact/Progress structure for scenario D; polymorphic attachment link; due-or-overdue catch-up query with a processed flag; idempotent recurring-item generation.
- Carry forward from Dotstell as design input: generic typed link table between entities; embedding columns kept optional beside the relational record.
- Treat PMS's weaknesses as explicit requirements for our own model: decimal money with currency, immutable transactions with computed balance, counterparty as a person reference, settlement as a state rather than a deletion, delivery confirmation before a reminder is marked sent.

# Open questions (need a running instance)

1. PMS: can an issue be marked resolved through the API, and how does the frontend do it? (`setResolved` has no backend caller.)
2. PMS: does `DiscordService::sendWebhookMessage` throw on a failed HTTP call, or are failed reminders silently marked processed?
3. PMS: does `pms:security:jwt:generate-internal-token` always issue non-expiring tokens (`hasOption` usage)?
4. PMS: real memory/CPU footprint of the five-container stack on a small home server; behaviour when started without outbound network.
5. PMS: is the Notifier Proxy Logger required for email reminders in practice, and is it still maintained? (Separate repository, not examined.)
6. Dotstell: footprint and operational effort of a self-hosted Supabase stack; whether all features work against self-hosted Supabase.
7. Dotstell: project trajectory after the sharp drop in commits since 2026-11.
