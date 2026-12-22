# 07 — Knowledge-management apps: AFFiNE, AppFlowy (+ AppFlowy-Cloud), SiYuan, Logseq

Workstream notebook. Static analysis only (no Docker daemon, nothing was executed). All evidence is `path:line` relative to each repo root, from local clones.

| Repo | Clone HEAD (date) | Commits, last 12 months | Total commits |
|---|---|---|---|
| toeverything/AFFiNE (`canary`) | `168c75c3` (2026-12-20) | 813 | 11,687 |
| AppFlowy-IO/AppFlowy (`main`) | `8fcee27d` (2026-10-28) | 3 | 7,211 |
| AppFlowy-IO/AppFlowy-Cloud (`main`) | `c5bcfd33` (2026-09-11) | 15 | 2,644 |
| siyuan-note/siyuan (`master`) | `b490d023` (2026-12-10) | 12,034 | 32,676 |
| logseq/logseq (`master`) | `329f10fc` (2026-12-21) | 3,842 | 26,258 |

Classification vocabulary used in the tables: **Implemented and verified** (ran it) / **Implemented but not tested** (code read) / **Documented but not verified** / **Partially implemented** / **Requires configuration** / **Requires a plugin** / **Requires custom development** / **Not supported** / **Unknown**. Nothing in this notebook is "Implemented and verified", because nothing could be run.

## 0. Cross-project conclusions

**Facts**

1. None of the four has an obligation, ledger, payment, balance or follow-up-policy concept. The closest things are generic number/relation/rollup columns (SiYuan, AppFlowy) and task properties (Logseq).
2. None has a server-side reminder engine that delivers notifications until a condition is met:
   - AFFiNE's `Notification` types are collaboration events only (mention, invitation, comment) — `packages/backend/server/schema.prisma:1272-1283`.
   - AppFlowy reminders are evaluated by a 30-second timer inside the Flutter client — `frontend/appflowy_flutter/lib/user/application/reminder/reminder_bloc.dart:457-463`.
   - SiYuan's block reminder is a call to the vendor's cloud and is gated on a paid subscription — `kernel/model/blockial.go:28-29`, `kernel/model/cloud_service.go:181-194`.
   - Logseq has scheduled/deadline/repeat properties (`deps/db/src/logseq/db/frontend/property.cljs:340-377`); no notification delivery code was found in `src/main` for them.
3. Three of the four store content as CRDT/opaque blobs or as a document tree, not as relational rows an external service can join against:
   - AFFiNE: `snapshots.blob Bytes` and `updates.blob Bytes` — `packages/backend/server/schema.prisma:648-651,692-695`.
   - AppFlowy-Cloud: `af_collab.blob BYTEA` — `migrations/20230906102652_collab.sql:2-4`.
   - Logseq DB graphs: SQLite holding a Datascript `kvs` store (`deps/db-sync/README.md:82`).
   - SiYuan is the exception in practice: `.sy` JSON files are the source, with a derived SQLite index (`blocks`, `attributes`, `refs`, FTS5) that is queryable over HTTP — `kernel/sql/database.go:184,266,289,342`.
4. Licensing rules out using any of them as embedded code in a permissively licensed or proprietary product: AFFiNE's server is under a non-open "Enterprise Edition" licence; AppFlowy, SiYuan and Logseq are AGPL-3.0.

**Recommendation (traceable to the facts above)**

- Do not adopt any of these as the system of record for obligations, payments or follow-ups. That would force financial truth into CRDT blobs or free-form documents (fact 3) with no reminder engine (fact 2).
- If a human-facing notes/second-brain UI is wanted beside our backend, **SiYuan** is the only one with a headless Docker server and a large documented token-authenticated HTTP API (§3). Treat it as an optional external service reached over HTTP, never as a library. **Logseq** is second, via its CLI and self-hostable sync server's REST API, with caveats (§4).
- Borrow ideas, not code: block references and backlinks, journals as a capture stream, typed properties, tags-as-classes, database views over the same records, org-mode repeater semantics.

**How each separates permanent information from actionable tasks**

| Project | Mechanism | Evidence |
|---|---|---|
| AFFiNE | No first-class distinction. Tasks are todo-list blocks or rows of a database block with select/checkbox/date columns. | `blocksuite/affine/data-view/src/property-presets/` (checkbox, date, select, multi-select, number, progress, text) |
| AppFlowy | No first-class distinction. Documents vs. database rows; a task is a row with checkbox/checklist/date fields; a date cell may carry a `reminder_id`. | `frontend/rust-lib/flowy-database2/src/services/field/type_options/`; `.../entities/type_option_entities/date_entities.rs:27,63` |
| SiYuan | Everything is a block. Task-list items are a block subtype; structure is added with block attributes and attribute-view (database) rows. | `kernel/sql/database.go:184` (`type`, `subtype`, `ial` columns), `kernel/av/av.go:167-184` |
| Logseq | Strongest: a block becomes a task by carrying the `#Task` tag and a `status` property (Backlog/Todo/Doing/In Review/Done/Canceled), plus `scheduled`, `deadline` and repeat properties. Everything else is plain knowledge. | `deps/db/src/logseq/db/frontend/property.cljs:300-377`; `docs/cli/logseq-cli.md:344` |

**"Remember my Honda HR-V needs major maintenance at 45,000 km" through an API**

| Project | Store via API | Retrieve via API | Classification |
|---|---|---|---|
| AFFiNE | MCP `create_document` exists but is only registered when the server runs in dev or canary (`packages/backend/server/src/plugins/copilot/mcp/provider.ts:210-213`); otherwise an undocumented GraphQL/Yjs sync path. | MCP `read_document`, `doc_search` (`provider.ts:119,159,208`), requires copilot enabled (`mcp/controller.ts:49`). | Partially implemented |
| AppFlowy | `POST /api/workspace/{id}/database/{db}/row` or quick-note endpoint in the archived open-source server (`src/api/workspace.rs:386-410`). | `GET .../row/detail`, `/api/search` (`src/api/workspace.rs:402-404`, `src/api/search.rs:18`). | Implemented but not tested (legacy server only) |
| SiYuan | `/api/block/appendDailyNoteBlock`, `/api/filetree/createDocWithMd`, `/api/attr/setBlockAttrs` (`kernel/api/router.go:491,328,547`). | `/api/query/sql`, `/api/search/fullTextSearchBlock` (`router.go:424,442`). | Implemented but not tested |
| Logseq | CLI `upsert`/`add` against a local graph, or `POST /api/v1/graphs/:id/capture` on the sync server (`deps/db-sync/src/logseq/db_sync/worker/routes/semantic.cljs:44`). | CLI `query`/`search`; REST `GET .../pages`, `.../tasks`. | Implemented but not tested |

In all four the "45,000 km" trigger would be inert text or a number property: nothing evaluates an odometer condition. That needs custom development everywhere.

---

## 1. AFFiNE

### 1.1 Summary verdict

A local-first document + whiteboard + database-block workspace. Clients hold Yjs documents; the server is a sync, auth, storage and AI gateway rather than a queryable record store. The server directory is under a licence that forbids production use without a subscription, and write access for external agents is disabled in stable builds. **Not a viable backend foundation. Reuse ideas only**; the MIT-licensed BlockSuite editor is a possible UI component much later.

### 1.2 Architecture

- **Client**: React/Electron/mobile apps in `packages/frontend/*`; editor framework in `blocksuite/` (database block: `blocksuite/affine/blocks/database/src`, views: `blocksuite/affine/data-view/src/view-presets/{table,kanban,calendar}`).
- **Server**: NestJS 11 + Apollo GraphQL + Prisma + socket.io + ioredis + yjs (`packages/backend/server/package.json:28,37,62,85,90,108,146`), with a Rust native module (`packages/backend/native`).
- **Storage**: Postgres. Document content is binary: `Snapshot.blob Bytes`, `Update.blob Bytes`, `SnapshotHistory.blob` (`schema.prisma:648-651,692-695,706-710`). Relational tables cover users, workspaces, permissions, billing, AI sessions, calendar accounts — not document content or database rows.
- **API**: GraphQL (`src/schema.gql`, `type Mutation` at line 1638; 153 field definitions with arguments); REST controllers for auth, setup, workspaces (blobs/doc binaries), copilot, calendar (`grep @Controller`, e.g. `src/core/workspaces/controller.ts:38`, `src/plugins/copilot/controller.ts:53`). No versioned public API document for third parties was found in the repo.
- **MCP endpoint**: `POST /api/workspaces/:workspaceId/mcp`, bearer credential with `READ_ONLY`/`READ_WRITE` mode (`src/plugins/copilot/mcp/controller.ts:50-51,70-90`; `schema.prisma:1396-1425`). Tools: `read_document`, `doc_search` always; `create_document`, `update_document`, `update_document_meta` only when `accessMode === READ_WRITE && (env.dev || env.namespaces.canary)` (`provider.ts:208-213`). The create tool's own description says it does not support database blocks (`provider.ts:218-219`).
- **Deployment**: `.docker/selfhost/compose.yml` — `affine` server (port 3010), a one-shot migration job, `redis`, `pgvector/pgvector:pg16`.
- **Search**: indexer plugin with `embedded`, `elasticsearch`, `manticoresearch` providers (`src/plugins/indexer/config.ts:5-8`).

```mermaid
flowchart LR
  subgraph Clients
    W[Web / Electron / Mobile<br/>BlockSuite + Yjs docs<br/>local SQLite/IndexedDB]
  end
  subgraph Server["packages/backend/server (EE licence)"]
    G[GraphQL + REST<br/>NestJS]
    S[socket.io sync]
    M[MCP endpoint<br/>read-only in stable]
    C[Copilot plugin<br/>OpenAI/Anthropic/Gemini/fal]
    N[Rust native runtime<br/>quota + licence checks]
  end
  W <-->|Yjs updates| S
  W --> G
  X[External agent] --> M
  S --> PG[(Postgres + pgvector<br/>snapshots.blob / updates.blob)]
  G --> PG
  G --> R[(Redis)]
  C --> LLM[(LLM providers)]
  G --> N
```

### 1.3 Capability table

| Capability | Classification | Evidence / note |
|---|---|---|
| Rich documents, whiteboard | Implemented but not tested | `blocksuite/affine/blocks/*` |
| Database blocks (table, kanban, calendar views) | Implemented but not tested | `blocksuite/affine/data-view/src/view-presets/` |
| Column types: text, number, select, multi-select, date, checkbox, progress, image, link, created-time | Implemented but not tested | `blocksuite/affine/data-view/src/property-presets/`, `blocksuite/affine/blocks/database/src/properties/` |
| Relation / rollup / formula columns | Not supported | No such preset directory in either location above |
| Doc links / backlinks | Unknown | Not inspected; server exposes `pages/:id/references`-style data only via indexer — needs checking |
| Server-side queryable rows for database blocks | Not supported | Content stored as `Bytes` blobs (`schema.prisma:648-651`) |
| Documented public API for external create/query | Not supported | Only internal GraphQL schema (`src/schema.gql`) and MCP |
| External read via MCP | Requires configuration | Copilot must be enabled (`mcp/controller.ts:49`) and a credential issued (`schema.prisma:1401`) |
| External write via MCP | Partially implemented | Dev/canary only (`provider.ts:210-213`); no database rows |
| Reminders / scheduling engine | Not supported | Notification types are collaboration-only (`schema.prisma:1272-1283`); cron jobs are housekeeping (`src/core/*/job.ts`) |
| Calendar integration (external account sync) | Implemented but not tested | `src/plugins/calendar/`, `schema.prisma:1427-1555`; purpose appears to be showing external calendars, not reminders |
| AI (copilot) | Requires configuration | Provider keys for openai/anthropic/gemini/fal (`src/plugins/copilot/config.ts:43`); BYOK tables (`schema.prisma:901`) |
| Self-hosting via Docker Compose | Documented but not verified | `.docker/selfhost/compose.yml` |
| Plugin architecture for third parties | Unknown | No plugin module found in `packages/frontend/core/src/modules` by keyword; server "plugins" are internal NestJS modules |
| People/relationship model | Not supported | No such tables or block types found |
| Ledger / money | Not supported | `Payment*` tables are AFFiNE's own billing (`schema.prisma:1011-1190`) |

### 1.4 Licence and reuse

Exact situation from the root `LICENSE` (lines 1-7):

| Path | Licence |
|---|---|
| `packages/backend/**` (server and `native`) | "AFFiNE Enterprise Edition (EE) license" — `packages/backend/server/LICENSE`, also copied to `packages/backend/native/LICENSE` |
| `packages/common/native/**` | Same EE licence — `packages/common/native/LICENSE` |
| Everything else (`blocksuite/**`, `packages/frontend/**`, `packages/common/*` except `native`) | MIT — `LICENSE-MIT` |
| Third-party components | Their original licences |

Key EE terms (`packages/backend/server/LICENSE:6-24`): production use only with agreement to AFFiNE's subscription terms and "a valid AFFiNE Enterprise Edition subscription for the correct number of user seats"; modifications are owned by AFFiNE; copying/modifying allowed for development and testing; otherwise forbidden to "copy, merge, publish, distribute, sublicense, and/or sell". The same file then says the EE licence applies only to the part "not distributed as part of AFFiNE Community Edition (CE)" and that CE parts are "copyrighted under the MPL2.0 license" (lines 26-31). The repo does not delimit which backend files are CE. **This ambiguity is a legal open question, not something to build on.**

Feature gating in self-hosted mode: the native runtime clamps non-commercial self-hosted grants to 10 seats, 100 GiB storage, 100 MiB per blob and disables unlimited copilot (`packages/backend/native/src/license_v2.rs:29-31,481-492`); admin grants on self-hosted "require a signed license" (`src/core/entitlement/service.ts:22-25`). Irrelevant to a single user in size, but it shows licence enforcement is compiled into the server.

| Reuse mode | Assessment |
|---|---|
| Reuse server code | No — EE licence |
| Fork | No for the server; possible for MIT front-end/BlockSuite |
| External service | Weak — no stable write API, blobs server-side |
| Ideas | Yes — database block with multiple views over one dataset; MCP credential model with access modes, rotation "family/generation" and grace period (`schema.prisma:1401-1425`) |

### 1.5 Maturity

Active: 813 commits in 12 months, 45 distinct authors in the last 3 months. CI workflows include `build-test.yml`, `copilot-test.yml`, release pipelines (`.github/workflows/`). Server tests under `packages/backend/server/src/__tests__` (29 entries) and `e2e/`. Runtime quality not verified.

### 1.6 Scenario assessment

| Scenario | Assessment |
|---|---|
| A — daily reminder until paid | Not supported; no reminder engine |
| C — loan with partial repayments | Not supported; no relations/rollups, no ledger |
| F/G — permanent memory + retrieval with sources | Partially: docs + `doc_search` over MCP (read-only in stable); source = doc id |
| I — restart recovery | Postgres-backed snapshots; nothing scheduled to recover. Not tested |
| J — LLM outage | Core editing does not depend on copilot (it is a plugin gated by `@CopilotEnabled`); MCP access does sit behind the copilot flag |

### 1.7 Scores (0–5)

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 3 | Good documents and search, but content is CRDT blobs and external access is read-mostly |
| Task & obligation management | 1 | Todo blocks and database rows only |
| Conditional follow-up engine | 0 | None |
| Financial obligations & partial payments | 0 | None |
| People & relationships | 0 | None |
| API & extensibility | 1 | Undocumented GraphQL; MCP write disabled in stable |
| Linux/Docker deployment | 3 | Compose file present; not run |
| Reliability & data integrity | 2 | Unverified; snapshot history exists |
| Resource efficiency | 2 | Node server + Postgres + Redis; not measured |
| License & reuse compatibility | 1 | Server under EE licence; only front-end is MIT |

### 1.8 Open questions

- Which backend files, if any, are "Community Edition" under MPL-2.0? Needs a written answer from the vendor.
- Does a stable-channel image expose MCP write tools at all? Code says no.
- Actual RAM/CPU footprint of the compose stack — needs a test run.

---

## 2. AppFlowy + AppFlowy-Cloud

### 2.1 Summary verdict

Technically the most relevant database model of the four on the client side (typed fields including relation, checklist, date with reminder), and the open-source server does expose REST endpoints for database rows. But the open-source server repo declares itself archived and unmaintained, and current servers are built from a closed commercial codebase with a one-seat free tier. **Not a viable foundation. Reuse ideas only.**

### 2.2 Development status (facts only)

- AppFlowy client repo: 3 commits in the last 12 months; the last code change before README/i18n edits is 2025-11-06 (`git log`).
- AppFlowy-Cloud repo: 15 commits in 12 months, mostly env/nginx changes; last 2026-09-11.
- The AppFlowy-Cloud `README.md` at HEAD states (text added in commits of 2026-08-31, visible in `git diff HEAD~4 HEAD -- README.md`):
  - "This repository is archived and is no longer used to build or distribute the latest AppFlowy self-hosted server."
  - Official Docker images "are built from AppFlowy's actively maintained commercial server codebase".
  - "Do not build the server from this archived `appflowy-cloud` repository … using a server built from this repository may result in missing or incompatible features."
  - The commercial self-hosted distribution has a free tier with "One User Seat (per instance)" and up to 3 guest editors.
  - AppFlowy Web and Flutter "remain entirely open source"; active codebases are being "consolidated … within private repositories", with Flutter code to be merged back "at a later stage".
- Consistent with that, `docker-compose.yml` pulls prebuilt images only: `appflowyinc/appflowy_cloud`, `gotrue`, `admin_frontend`, `appflowy_ai`, `appflowy_worker`, `appflowy_search`, `appflowy_web` (lines 65,161,173,186,219,248,300). The source for `appflowy_ai` and `appflowy_search` is not in this repo.
- The commercial repo (AppFlowy-SelfHost-Commercial) and AppFlowy-Web were not cloned; their contents are **unknown**.

### 2.3 Architecture

- **Client** (`AppFlowy/frontend`): Flutter UI (`appflowy_flutter`) over a Rust core (`rust-lib/flowy-*`) through FFI (`dart-ffi`). Local SQLite via Diesel migrations (`rust-lib/flowy-sqlite/migrations/`), collab CRDT documents, local search and vector crates (`flowy-search`, `flowy-sqlite-vec`), AI crate (`flowy-ai`).
- **Server** (`AppFlowy-Cloud`): Rust/actix-web. Scopes: `/api/workspace`, `/api/user`, `/api/search`, `/api/chat`, `/api/ai`, `/api/file_storage`, `/api/import`, `/ws` (`src/api/*.rs`, e.g. `src/api/workspace.rs:102`). Services `appflowy-collaborate`, `appflowy-worker` (`services/`).
- **Storage**: Postgres with pgvector; collab objects stored as `af_collab.blob BYTEA`, partitioned by type (document, database, database_row, folder…) (`migrations/20230906102652_collab.sql:2-24`); embeddings table (`migrations/20240614171931_collab_embeddings.sql`); Redis; S3/MinIO for files.
- **Auth**: GoTrue JWT bearer (`src/biz/authentication/jwt.rs:145-147`). No API-key mechanism was found.
- **Compose footprint**: 11 services — nginx, minio, postgres, redis, gotrue, appflowy_cloud, admin_frontend, ai, appflowy_worker, appflowy_search, appflowy_web (`docker-compose.yml:4-298`).

```mermaid
flowchart LR
  F[Flutter app + Rust core<br/>local SQLite + collab CRDT] <-->|/ws collab sync| AC
  WEB[appflowy_web image] --> NG[nginx]
  NG --> AC[appflowy_cloud<br/>actix-web REST + WS]
  NG --> GT[GoTrue auth]
  AC --> PG[(Postgres + pgvector<br/>af_collab.blob BYTEA)]
  AC --> RD[(Redis)]
  AC --> S3[(MinIO / S3)]
  AC --> AI[appflowy_ai image<br/>closed source]
  AC --> SR[appflowy_search image<br/>closed source]
  WK[appflowy_worker] --> PG
  EXT[External service] -->|JWT bearer| AC
```

### 2.4 Capability table

| Capability | Classification | Evidence / note |
|---|---|---|
| Documents | Implemented but not tested | `frontend/rust-lib/flowy-document` |
| Databases with grid/board/calendar | Implemented but not tested | `frontend/rust-lib/flowy-database2` |
| Field types: text, number, date, time, timestamp, checkbox, checklist, select, URL, media, relation, AI summary, AI translate | Implemented but not tested | `flowy-database2/src/services/field/type_options/` (directory names) |
| Rollup / formula fields | Not supported | No such type-option directory |
| Row documents | Implemented but not tested | Server row insert accepts `document` (`src/api/workspace.rs:2610-2613`) |
| Reminder on a date cell | Partially implemented | `reminder_id` on date cells (`date_entities.rs:27,63`); firing is client-side on a 30 s timer (`reminder_bloc.dart:457-463`), local notification (`workspace/application/notification/notification_service.dart:36`) — nothing fires if the app is closed |
| Repeat-until-condition follow-up | Not supported | — |
| REST API for database rows | Implemented but not tested | list/add/upsert rows, list/add fields, changed rows, row details (`src/api/workspace.rs:386-404`) — legacy open-source server only |
| Quick-note capture endpoint | Implemented but not tested | `src/api/workspace.rs:406-410`; `migrations/20241216080018_quick_notes.sql` |
| Search API | Implemented but not tested | `src/api/search.rs:18`; current deployments use the closed `appflowy_search` image (`docker-compose.yml:248`) |
| API tokens for third parties | Not supported | Only GoTrue JWT (`src/biz/authentication/jwt.rs:145`) |
| AI features | Requires configuration | OpenAI key in `deploy.env:239-245`; server AI is a closed image; client has `flowy-ai` with local-model tables (`flowy-sqlite/migrations/2025-04-25-071459_local_ai_model`) |
| Self-hosting | Requires configuration | 11-service compose; vendor says not to build from this repo |
| People / relationships | Requires custom development | Could be modelled as a database with relation fields |
| Ledger / balances | Requires custom development | Number fields only; no rollup |

### 2.5 Licence and reuse

| Item | Licence | Evidence |
|---|---|---|
| AppFlowy (client) | AGPL-3.0 | `LICENSE:1-2` |
| AppFlowy-Cloud source in this repo | AGPL-3.0 | `LICENSE:1-2` |
| Commercial self-hosted software (prebuilt images) | Proprietary "APPFLOWY PTE. LTD. SOFTWARE LICENSE AGREEMENT" | `SELF_HOST_LICENSE_AGREEMENT.md` (added 2025-09-16 per `git log`) |

Terms of the commercial agreement: per-server licence for "internal business purposes"; no copying, modification, distribution or reverse engineering; licence key bound to one machine; "Reselling license and custom client are not allowed"; one-year term with annual fee (`SELF_HOST_LICENSE_AGREEMENT.md` §1-4). Whether the free tier requires a licence key is **unknown** (not in the file).

So: self-hosting the archived AGPL server is free but unmaintained and, per the vendor, incompatible with newer clients; self-hosting the current server is under a proprietary agreement with a one-seat free tier. The "no custom client" clause conflicts directly with putting our own adapters in front of it.

| Reuse mode | Assessment |
|---|---|
| Reuse code | AGPL only; server is frozen |
| Fork | Would mean maintaining an abandoned Rust server and a CRDT stack alone |
| External service | No — proprietary current server, JWT-only auth |
| Ideas | Yes — typed field/type-option model, relation fields, row = record + attached document, quick-note capture endpoint |

### 2.6 Maturity

Tests exist (`AppFlowy-Cloud/tests/{collab,workspace,search,sql_test,...}`, `frontend/rust-lib/event-integration-test`); CI workflows present (`AppFlowy-Cloud/.github/workflows/integration_test.yml`, `stress_test.yml`). Trajectory of the public repos is effectively stopped (§2.2).

### 2.7 Scenario assessment

| Scenario | Assessment |
|---|---|
| A | Not supported server-side; client-only one-shot reminders |
| C | Requires custom development; rows + relation fields could hold payments but no computed balance |
| F/G | Possible via row/doc + search endpoints on the legacy server; untested |
| I | Reminders live in the client; a closed app means no reminder at all |
| J | Database/document CRUD is independent of AI; AI fields (summary/translate) would fail — untested |

### 2.8 Scores

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 3 | Docs + databases + search, behind CRDT blobs |
| Task & obligation management | 2 | Rows with checklist/date/select; no obligation semantics |
| Conditional follow-up engine | 1 | Client-side one-shot reminders only |
| Financial obligations & partial payments | 1 | Number + relation fields, no rollup or ledger |
| People & relationships | 1 | Only as a user-built database |
| API & extensibility | 2 | Real row REST API, but JWT-only and in an archived server |
| Linux/Docker deployment | 2 | 11 services; supported path is proprietary images |
| Reliability & data integrity | 2 | Unverified; frozen codebase |
| Resource efficiency | 1 | Heaviest stack of the four; not measured |
| License & reuse compatibility | 1 | AGPL legacy + proprietary current server forbidding custom clients |

### 2.9 Open questions

- Contents and licence of AppFlowy-SelfHost-Commercial and AppFlowy-Web (not cloned).
- Whether the current commercial server still exposes the `/api/workspace/.../database/.../row` endpoints.

---

## 3. SiYuan

### 3.1 Summary verdict

The best fit of the four as an **optional external notes/knowledge service**: a single Go kernel that runs headless in Docker, stores plain JSON files, indexes them into SQLite with FTS5, and exposes a large, documented, token-authenticated HTTP API including raw SQL queries, databases with relation and rollup columns, and event-driven database automations. It is still a single-user note app: no ledger, no self-contained reminder engine, AGPL, and third-party sync is gated on a paid account. **Use as an external service at most; borrow its block/attribute/SQL-index design.**

### 3.2 Architecture

- **Kernel** (`kernel/`, Go, gin): HTTP API (791 `ginServer.Handle` registrations in `kernel/api/router.go`), in-process cron (`kernel/job/cron.go:17-43`), task queue (`kernel/task/queue.go`), SQL index (`kernel/sql`), attribute views (`kernel/av`), AI agent, MCP server, long-term memory (`kernel/agent`, `kernel/mcp`, `kernel/memory`).
- **Front end** (`app/`, TypeScript/Electron) served by the kernel in browser mode; mobile/HarmonyOS wrappers embed the same kernel (`kernel/mobile`, `kernel/harmony`).
- **Storage**: `.sy` JSON document files (format documented in `docs/SY-FORMAT.md`) are the source of truth. SQLite is a derived index: tables `blocks`, `spans`, `assets`, `attributes`, `refs`, `block_embeddings`, and `blocks_fts` FTS5 virtual table (`kernel/sql/database.go:184,237,253,266,289,313,342`). Built with `-tags "fts5 sqlcipher"` (`Dockerfile`, go-build stage).
- **API**: documented in `docs/API.md` and `docs/API-CONTRACTS.md`; auth `Authorization: Token xxx` (`docs/API.md:153`, `kernel/model/session.go:281-300`). Typed contracts in `kernel/apicontract/` with many `contract_*_test.go` files.
- **Access control**: a single access authorisation code from flag or `SIYUAN_ACCESS_AUTH_CODE` (`kernel/util/working.go:113-133`) plus the API token. No user table was found; multi-user support is **not supported** as far as code reading shows (a `publish` read-only mode exists, `kernel/conf/publish.go`).
- **Sync**: providers SiYuan cloud, S3, WebDAV, local (`kernel/conf/sync.go:74-77`).
- **Deployment**: multi-stage `Dockerfile` ending in Alpine, `EXPOSE 6806`, `CMD ["serve"]`; image also bundles an OCR worker with ONNX runtime.

```mermaid
flowchart LR
  UI[Browser / Electron / Mobile UI] --> K
  EXT[External service<br/>Authorization: Token] --> K
  AG[MCP client] -->|/mcp OAuth| K
  subgraph K["SiYuan kernel (Go, port 6806)"]
    API[HTTP API ~790 routes]
    AV[Attribute views<br/>relation / rollup / automation]
    CR[In-process cron + task queue]
    AI[Agent + long-term memory]
  end
  K --> FS[(.sy JSON files + assets<br/>source of truth)]
  K --> SQ[(SQLite index<br/>blocks / attributes / refs / FTS5)]
  K -.optional, paid.-> SY[SiYuan cloud<br/>sync, reminders, inbox]
  K -.optional, paid.-> S3[(S3 / WebDAV)]
  AI -.optional.-> LLM[(LLM provider)]
```

### 3.3 Capability table

| Capability | Classification | Evidence / note |
|---|---|---|
| Block-based documents, stable block IDs | Implemented but not tested | `kernel/sql/database.go:184` (`id, parent_id, root_id, type, subtype, ial`) |
| Block references / backlinks | Implemented but not tested | `refs` table (`database.go:289`); backlink handlers in `kernel/api` |
| Custom block attributes | Implemented but not tested | `/api/attr/setBlockAttrs` (`router.go:547`), `attributes` table (`database.go:266`) |
| Databases (attribute views) with table/list/gallery/kanban views | Implemented but not tested | `docs/API.md:2216`; `kernel/av/` |
| Column types incl. number, date, select, checkbox, relation, rollup, template | Implemented but not tested | `kernel/av/av.go:167-184` |
| Add rows / set cell values over HTTP | Implemented but not tested | `/api/av/addAttributeViewBlocks`, `appendAttributeViewDetachedBlocksWithValues`, `setAttributeViewBlockAttr`, `batchSetAttributeViewBlockAttrs`, `renderAttributeView` (`router.go:892-931`) |
| SQL queries over HTTP | Implemented but not tested | `/api/query/sql` (`router.go:424`); `docs/API.md:1560-1594`. Docs state SQL writes touch only the derived index and do not update source documents (`docs/API.md:1576`) |
| Full-text search (FTS5) | Implemented but not tested | `blocks_fts` (`database.go:342`); `/api/search/fullTextSearchBlock` (`router.go:442`) |
| Semantic/vector index | Partially implemented | `block_embeddings` table (`database.go:313`); behaviour not inspected |
| Daily-note capture over HTTP | Implemented but not tested | `/api/block/appendDailyNoteBlock` (`router.go:491`) |
| Database automations | Implemented but not tested | Triggers `added`, `changed`, `block`, `manual` (`kernel/av/automation.go:21-31`). No time/schedule trigger in the rule struct |
| Block reminder | Requires configuration | `/api/block/setBlockReminder` (`router.go:501`) forwards to the vendor cloud (`kernel/model/cloud_service.go:181-194`); `SetCloudReminder` rejects non-subscribers (`kernel/model/blockial.go:28-33`). Not self-contained |
| Repeat-until-condition follow-up | Not supported | — |
| In-app notification push | Implemented but not tested | `/api/notification/pushMsg` (`router.go:879`) — shows a message in the UI; not a channel to phone/Telegram |
| Headless Docker server | Documented but not verified | `Dockerfile` (`CMD ["serve"]`, port 6806) |
| API token auth | Implemented but not tested | `kernel/model/session.go:281-300` |
| Multi-user | Not supported | Single access code (`kernel/util/working.go:121-133`) |
| Sync to S3/WebDAV | Requires configuration | Requires a logged-in SiYuan account that is a paid user (`kernel/model/sync.go:476-490`) |
| Sync to vendor cloud | Requires configuration | Requires subscription (`sync.go:481-485`) |
| Plugins | Implemented but not tested | `app/src/plugin/{API,EventBus,Menu,Setting}.ts`; marketplace code `kernel/bazaar` |
| MCP server | Implemented but not tested | `/mcp` with OAuth (`kernel/api/mcp_oauth.go:79`, `router.go:67-81`); tools for block, document, database, search, sql, dailynote, memory, inbox… (`kernel/mcp/tools/`) |
| AI agent, long-term memory | Partially implemented | `kernel/agent`, `kernel/memory`; `docs/LONG-TERM-MEMORY.md` says the document does "not imply that every currently released version provides these APIs" |
| Mobile clients | Implemented but not tested | `kernel/mobile`, `kernel/harmony`; app store builds not inspected |
| People / relationships | Requires custom development | A database with relation columns |
| Ledger / partial payments | Requires custom development | Number + relation + rollup columns could show a balance in a view; no transactional integrity |

### 3.4 Licence and reuse

- AGPL-3.0 for the whole repo (`LICENSE:1-2`; SPDX header `AGPL-3.0-or-later` in e.g. `kernel/job/cron.go:3`). No per-directory exceptions found. `THIRD_PARTY_NOTICES.md` covers bundled components.
- Paid gating in code: `IsSubscriber()` / `IsPaidUser()` (`kernel/model/conf.go:1214-1230`) are checked at 27 call sites, covering cloud sync, third-party sync and cloud repository operations (`kernel/model/sync.go:481-490`, `kernel/model/repository.go:1598-1786`), cloud reminders (`blockial.go:29,62`), cloud asset hosting (`assets.go:1498,1533`). Core editing, databases, search and the HTTP API were not seen behind these checks.

| Reuse mode | Assessment |
|---|---|
| Reuse code | AGPL — only if our product is AGPL |
| Fork | Large fast-moving Go + TS codebase (12k commits/yr); a fork would be costly to keep current |
| External service | **Yes, plausible** — run the container, talk HTTP with a token. AGPL obligations attach to SiYuan itself, not to a separate program calling its API (legal confirmation advisable) |
| Ideas | Files as source of truth + rebuildable SQL index; block attributes; SQL-over-HTTP; typed API contracts with contract tests; automation rules attached to a database |

### 3.5 Maturity

Very high activity (12,034 commits in 12 months, 29 authors in 3 months). 1,737 Go test files under `kernel/`. CI: `cd.yml`, `dockerimage.yml`, `desktop-build.yml`, `vulnerability.yml`. Docker image pins base images by digest. Caveats: comments and some docs are Chinese-first; API surface is huge and evolving, with explicit "deprecated" contract tests (`kernel/api/contract_deprecated_test.go`), so stability across versions is **unknown**.

### 3.6 Scenario assessment

| Scenario | Assessment |
|---|---|
| A | Not supported locally; cloud reminder is one-shot and paid. An external scheduler would have to poll via SQL and deliver itself |
| C | A "Loans" and a "Payments" database joined by relation with a rollup sum is feasible as a view (code read only); no enforcement, no audit trail beyond document history |
| F/G | Strong: append to daily note or create doc, retrieve by SQL/FTS with block IDs as sources |
| I | Files + rebuildable index; `AutoFixIndex` job every minute (`cron.go:37`). No scheduled reminders to lose. Not tested |
| J | Kernel functions without AI; agent/memory features degrade — untested |

### 3.7 Scores

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 4 | Blocks, refs, attributes, FTS5 and SQL over HTTP — code read, not run |
| Task & obligation management | 2 | Task blocks and database rows; no obligation semantics |
| Conditional follow-up engine | 1 | Event-triggered database automations; no time-based or until-done reminders |
| Financial obligations & partial payments | 1 | Relation + rollup can display a balance; no ledger |
| People & relationships | 1 | User-built database only |
| API & extensibility | 4 | Documented token API, SQL endpoint, plugins, MCP |
| Linux/Docker deployment | 3 | Single-container Dockerfile; not built or run here |
| Reliability & data integrity | 3 | Plain-file source + rebuildable index, heavy test suite; unverified |
| Resource efficiency | 3 | One Go process + SQLite; image also carries OCR/ONNX; not measured |
| License & reuse compatibility | 2 | AGPL; usable as a separate service; sync features need a paid account |

### 3.8 Open questions

- Memory/CPU of the container with a realistic workspace.
- Behaviour of concurrent API writes from an external service while a UI session is open.
- Whether database rollups over relations compute sums as expected through `renderAttributeView`.
- API stability guarantees between releases.

---

## 4. Logseq

### 4.1 Summary verdict

The strongest conceptual model for "notes vs. tasks" (journals, typed properties, tags as classes, task status/scheduled/deadline/repeat) and, in this snapshot, a real headless story: a CLI that drives a local `db-worker-node` over a SQLite graph, and a self-hostable Node sync server with a REST API and personal access tokens. But the sync server's authentication is wired to AWS Cognito, the Dockerfile only ships the static web app, there is no reminder delivery, and no financial model. **Do not fork. Possible optional companion via CLI/REST; primarily a source of domain ideas.**

### 4.2 Architecture

- **App**: ClojureScript (`src/main/frontend`), Electron shell (`src/electron`), Capacitor mobile (`android/`, `ios/`, `src/main/mobile`).
- **Data model**: DB graphs — Datascript persisted to SQLite; "Disk SQLite under `~/logseq/graphs` is the source of truth" (`docs/cli/logseq-cli.md`, db-worker-node section). File-based Markdown graphs: no `file-graph?` checks remain in `src/main/frontend` (0 matches) and Markdown graphs appear only as an import path (`src/main/frontend/handler/file_graph_import.cljs`; `deps/graph-parser/src/logseq/graph_parser/exporter.cljs`). A derived, one-way "Markdown Mirror" exists for Electron (`docs/adr/0016-markdown-mirror.md`). Classification of "edit Markdown files directly as a graph": **Not supported** in current code (inferred from absence; a runtime check would confirm).
- **Queries**: Datalog over Datascript; CLI `query` with custom queries (`cli/lib/query.ml:60-125`; `docs/cli/logseq-cli.md` "Custom Queries").
- **Local HTTP API (desktop)**: Electron-hosted server, default `127.0.0.1:12315`, `POST /api` with `{method,args}`, bearer token list, plus `/mcp` routes (`src/electron/electron/server.cljs:21-22,84-98,111-127,140-150,168`). Calls are proxied into the renderer window (`server.cljs:102-109`), so it needs the desktop app running.
- **CLI** (`cli/`, OCaml compiled to JS via Melange; `docs/cli/logseq-cli.md`): commands for graph, list task, add/upsert/update/remove, query, search, sync, server start/stop, and `bot` (`cli/lib/*.ml`). It manages a `db-worker-node` daemon bound to localhost on a random port.
- **Sync server** (`deps/db-sync`): Cloudflare Worker implementation plus a Node adapter for self-hosting with SQLite + filesystem storage only (`deps/db-sync/src/logseq/db_sync/node/config.cljs:12-45`). "Semantic" REST API under `/api/v1/graphs/:graph-id/...` for pages, blocks, properties, tags, tasks and `capture` (`deps/db-sync/src/logseq/db_sync/worker/routes/semantic.cljs:8-62`), with an OpenAPI build step (`deps/db-sync/package.json:26`). Graph-scoped personal access tokens, ADR status "Accepted" (`docs/adr/0023-db-sync-personal-access-tokens.md`). Auth configuration is Cognito issuer/client/JWKS; the start script defaults to Logseq's own Cognito pool (`deps/db-sync/start.sh:7-10`; `config.cljs:21-23`). The self-hosting ADR itself is still "Proposed" (`docs/adr/0001-nodejs-db-sync-server-adapter.md:4`).
- **Docker**: `Dockerfile` builds static assets and serves them with nginx — the web app only, no backend. No Dockerfile was found under `deps/db-sync`.

```mermaid
flowchart LR
  D[Desktop app Electron] --> DW[db-worker-node]
  CLI[logseq CLI<br/>OCaml/Melange on Node] --> DW
  DW --> SQL[(SQLite graph<br/>~/logseq/graphs)]
  D --> H[Local HTTP API :12315<br/>POST /api + /mcp<br/>needs desktop running]
  WEBAPP[Static web app<br/>nginx Docker image] --> OPFS[(Browser storage)]
  DW <-->|/sync WS| SY
  subgraph SY["deps/db-sync (Node adapter or CF Worker)"]
    SEM[/api/v1 semantic REST<br/>pages, blocks, tasks, capture/]
    PAT[Personal access tokens]
  end
  SY --> SS[(SQLite + filesystem assets)]
  SY --> COG[AWS Cognito JWT validation]
  EXT[External service] -->|PAT| SEM
  BOT[logseq bot listen<br/>needs Codex CLI] --> DW
```

### 4.3 Capability table

| Capability | Classification | Evidence / note |
|---|---|---|
| Journals, pages, blocks, linked references | Implemented but not tested | Core app; REST `pages/:id/references` (`semantic.cljs:16`) |
| Typed properties, tags as classes | Implemented but not tested | `deps/db/src/logseq/db/frontend/property.cljs`; REST tags/properties routes (`semantic.cljs:50-62`) |
| Tasks with status workflow | Implemented but not tested | `property.cljs:300-320` |
| Scheduled / deadline | Implemented but not tested | `property.cljs:340-353` |
| Repeating tasks (`.+`, `++`, `+` semantics) | Documented but not verified | `docs/recurring-tasks.md`; repeat properties `property.cljs:354-377` |
| Notification delivery for scheduled tasks | Not supported | No browser/OS notification calls found in `src/main` for tasks (keyword search); would need a runtime check to be certain |
| Datalog queries | Implemented but not tested | `cli/lib/query.ml` |
| File-based Markdown graphs | Not supported (import only) | See 4.2 |
| DB (SQLite) graphs | Implemented but not tested | `docs/cli/logseq-cli.md`; `package.json:28` (`better-sqlite3`) |
| Plugin API | Implemented but not tested | `libs/` (SDK, `index.d.ts`), `src/main/logseq/` |
| Desktop local HTTP API | Requires configuration | `src/electron/electron/server.cljs`; desktop app must be running; tokens configured in settings |
| Headless CLI | Documented but not verified | `docs/cli/logseq-cli.md`; needs OCaml/opam toolchain to build (`docs/cli/logseq-cli.md` "Build") or the npm package |
| Self-hosted sync server | Partially implemented | Node adapter exists; ADR "Proposed"; SQLite/filesystem only; Cognito-based auth |
| REST API for pages/blocks/tasks/capture | Implemented but not tested | `semantic.cljs:8-62`; whether all semantic routes are served by the Node adapter was not confirmed (`node/server.cljs:31` sets `DB_SYNC_PAT_ALLOW_GRAPH_OWNERS`, suggesting yes) |
| Personal access tokens | Implemented but not tested | `worker/handler/personal_access_token.cljs:14`; ADR 0023 |
| Auth without AWS Cognito | Unknown | Only Cognito keys in config (`node/config.cljs:21-23`); a self-run OIDC issuer may or may not work |
| End-to-end encrypted graphs via REST | Partially implemented | E2EE helper routes exist (`semantic.cljs:80-85`); server-side readability of encrypted graphs not analysed |
| Scheduled "bot" tasks | Requires configuration | `cli/lib/bot_scheduled.ml`; `bot listen` "requires a signed-in Codex CLI" (`docs/cli/logseq-cli.md:189`) — an LLM-agent runner writing results to the journal, not a reminder notifier |
| Docker deployment of a backend | Not supported | `Dockerfile` serves static files only |
| People / relationships | Requires custom development | Pages with a `#Person` tag and properties |
| Ledger / partial payments | Requires custom development | Number properties only; no aggregation engine beyond queries |

### 4.4 Licence and reuse

AGPL-3.0 for the repository (`LICENSE.md:1-2`); no per-directory exceptions were found. The sync server code is in-repo under the same licence. The hosted sync service and Cognito user pool are Logseq's own infrastructure.

| Reuse mode | Assessment |
|---|---|
| Reuse code | AGPL only; ClojureScript + OCaml toolchain is a steep dependency |
| Fork | No — huge, in rapid architectural flux (ADRs 0018-0022 describe ongoing front-end rewrites) |
| External service | Possible via CLI on the same host, or the Node sync server's REST API if the Cognito dependency can be replaced |
| Ideas | Yes — see below |

Ideas worth borrowing: journal as default capture stream; a block becomes a task by tag + status property rather than living in a separate silo; org-mode repeater semantics, documented precisely in `docs/recurring-tasks.md`; graph-scoped, expiring, hash-stored PATs with read/write scopes (ADR 0023); a `capture` endpoint; derived Markdown mirror for portability (ADR 0016).

### 4.5 Maturity

High activity (3,842 commits in 12 months, 47 authors in 3 months). Extensive CI per sub-package (`.github/workflows/deps-db.yml`, `deps-db-sync.yml`, `clj-e2e.yml`, `clj-rtc-e2e.yml`, `cli-sync-stress.yml`). 23 ADRs in `docs/adr`. The codebase is mid-transition (file graphs removed, sync redesigned, UI framework being replaced), so interfaces should be assumed unstable.

### 4.6 Scenario assessment

| Scenario | Assessment |
|---|---|
| A | Repeating task can model "every day"; nothing delivers the reminder or stops on payment |
| C | Not supported; custom properties and queries only |
| F/G | Strong for capture and retrieval (journal blocks, references, Datalog) through CLI/REST — untested |
| I | SQLite on disk; daemon lock-file recovery described in CLI docs. Not tested |
| J | Core graph operations do not need an LLM; `bot` features do |

### 4.7 Scores

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 4 | Journals, references, typed properties, Datalog; code/doc read only |
| Task & obligation management | 3 | Real task model with status, scheduled, deadline, repeat |
| Conditional follow-up engine | 1 | Repeat rules but no delivery or completion condition |
| Financial obligations & partial payments | 0 | None |
| People & relationships | 1 | Tag/property modelling only |
| API & extensibility | 3 | CLI, REST with PATs, plugin SDK, MCP — but Cognito-bound and in flux |
| Linux/Docker deployment | 2 | Dockerfile is static web app; sync server has no container recipe in repo |
| Reliability & data integrity | 3 | SQLite source of truth, heavy sync testing; unverified |
| Resource efficiency | 3 | Node processes + SQLite; not measured |
| License & reuse compatibility | 2 | AGPL; usable as separate service |

### 4.8 Open questions

- Can the Node sync adapter validate tokens from a non-Cognito OIDC issuer?
- Are all `/api/v1` semantic routes functional on the Node adapter (not just the Cloudflare Worker)?
- Does any client surface OS notifications for scheduled/deadline tasks?
- Is the CLI published as a ready-to-install npm package, or must it be built with opam?

---

## 5. Score summary

| Dimension | AFFiNE | AppFlowy | SiYuan | Logseq |
|---|---|---|---|---|
| Personal memory & retrieval | 3 | 3 | 4 | 4 |
| Task & obligation management | 1 | 2 | 2 | 3 |
| Conditional follow-up engine | 0 | 1 | 1 | 1 |
| Financial obligations & partial payments | 0 | 1 | 1 | 0 |
| People & relationships | 0 | 1 | 1 | 1 |
| API & extensibility | 1 | 2 | 4 | 3 |
| Linux/Docker deployment | 3 | 2 | 3 | 2 |
| Reliability & data integrity | 2 | 2 | 3 | 3 |
| Resource efficiency | 2 | 1 | 3 | 3 |
| License & reuse compatibility | 1 | 1 | 2 | 2 |

All scores rest on code reading; none on execution.

## 6. Decisions and rejected alternatives (this workstream)

| Decision | Basis |
|---|---|
| Reject AFFiNE as backend or fork | EE-licensed server (`LICENSE:5`), blob storage, no stable write API |
| Reject AppFlowy as backend or fork | Public server archived; current server proprietary with "no custom client" clause |
| Keep SiYuan as a candidate optional notes service | Headless container, documented token API, SQL endpoint |
| Keep Logseq as a source of task/journal design, not a component | AGPL, toolchain weight, Cognito-bound server, interfaces in flux |
| Obligations, ledger and follow-up engine need custom development regardless | No project implements them (§0) |

## 7. Things that would need testing before relying on any claim above

1. Bring up SiYuan in Docker; create a doc, append a daily-note block, add a database row, and read it back through `/api/query/sql` with a token; measure idle RAM.
2. Build a two-database loan/payments model in SiYuan with relation + rollup and check the computed balance through `renderAttributeView`.
3. Start Logseq's Node sync adapter with a non-Cognito issuer and try PAT creation and `POST /api/v1/graphs/:id/capture`.
4. Confirm on a stable AFFiNE image that MCP exposes only `read_document` and `doc_search`.
