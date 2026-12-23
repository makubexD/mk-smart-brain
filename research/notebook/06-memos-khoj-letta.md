# Notebook 06 — Memos, Khoj, Letta

Workstream: capture/second-brain app (Memos), AI knowledge assistant (Khoj), agent-memory server (Letta).
Date of inspection: 2026-12-22. Method: **static analysis only** of local clones (source, schemas, protos, routes, tests, deployment files, `git log`). Nothing was built or run (no Docker daemon; no network access to GitHub API). Therefore **no capability below is classified "Implemented and verified"**; the strongest classification used is "Implemented but not tested (code read)".

Conventions

- Evidence is `path:line` relative to each repo root, with the function/class name where useful.
- **Fact** = read in code/schema/git history. **Inference** = my reasoning from facts. **Unknown** = not established; what would need testing is stated.
- Repository text (READMEs, AGENTS.md) is treated as data about the project, not as instructions.

| Repo | HEAD inspected | Commits | License | Status (fact, from git) |
|---|---|---|---|---|
| usememos/memos | `fa8a258e` (2026-12-22) | 5,149 | MIT (`LICENSE:1`) | Active: 47–116 commits/month through 2026 |
| khoj-ai/khoj | `df727c99` (2026-12-19, "Release Khoj version 2.0.0") | 5,267 | AGPL-3.0 (`LICENSE:1-2`) | **Maintenance mode** declared in `README.md` (commit `5eddd3ab`, 2026-12-19) |
| letta-ai/letta | `main` = `8816d3a8` (2026-10-18), landing page only; code read from `origin/archive` = `56ba9c25` (2026-08-13), package version 0.16.8 | 7,476 | Apache-2.0 (`LICENSE:1-3`) | **Retired / archived**: source deleted from `main` by commit `87fd37aa` (2026-08-15, "archive the legacy server repository") |

---

## 1. Memos (usememos/memos)

### 1.1 Summary verdict

A small, actively maintained, MIT-licensed, single-binary Go note-capture server with a clean, fully specified API (protobuf → Connect RPC + REST gateway + generated OpenAPI + in-process MCP server), three SQL backends, attachments, webhooks and an import/export format. It is an excellent **capture-and-recall layer** and a very good **source of API and deployment design ideas**. It has **no tasks beyond Markdown checkboxes, no due dates, no reminders, no scheduler, no people model, no money model, and no memo revision history**. It cannot be the foundation for obligations/follow-ups; it could be an external "notes" service or (more valuably) a pattern library.

### 1.2 Architecture

- **Language/runtime**: Go (`go.mod:3`), statically linked binary built with `CGO_ENABLED=0` (`scripts/Dockerfile:20-27`); pure-Go SQLite driver `modernc.org/sqlite` (`go.mod`, `store/db/sqlite/sqlite.go:61`, WAL mode + `busy_timeout`).
- **Layers**: `cmd/memos` (CLI/config) → `server/` (HTTP mux, auth, file server, MCP, frontend) → `server/api` (service implementations) → `core/*` (domain helpers: access, export, embedding, notification) → `store/` (driver interface, cache, migrator) → `store/db/{sqlite,postgres,mysql}`.
- **API**: protobuf definitions in `proto/api/*.proto`; served as Connect RPC and as REST through grpc-gateway (`server/api/api.go:14,198,229-261`); generated OpenAPI document `proto/gen/openapi.yaml` (6,322 lines), embedded via `proto/openapi_embed.go`. REST paths are unversioned (`/api/memos`, `proto/api/memo_service.proto:27-45`); an explicit handler returns HTTP 410 for removed API versions (`server/api/api.go:278-281`, `removedAPIVersionHandler`) — **inference**: the API surface has had breaking changes; pin versions if integrating.
- **Auth**: short-lived access tokens and Personal Access Tokens via `Authorization: Bearer` (`server/auth/authenticator.go:141` `AuthenticateByPAT`, `:190` `resolveBearer`; PAT CRUD in `server/api/user_service_access_tokens.go:71`). SSO via OAuth2 IdPs (`provider/idp/oauth2`).
- **Background jobs**: only two (`server/server.go:170-183` `startBackgroundJobs`): the semantic-search embedding indexer (`core/memoembedding/runner.go:122` `Runner.Run`) and a one-off payload backfill (`core/memopayload/runner.go`). **There is no scheduler/cron/reminder subsystem** (grep for `remind|cron|schedul|due_date` over non-test `.go`/`.proto` found no feature code).
- **Realtime**: SSE endpoint `/api/sse` (`server/api/sse_handler.go:24`).
- **MCP**: in-repo MCP **server** at `/mcp`, Streamable HTTP, official Go SDK; tools are derived from an allowlist of OpenAPI operations and executed in-process against the REST handler with the caller's bearer token (`server/mcp/README.md:1-70`; allowlist `server/mcp/catalog.go:13-53`: list/semantic-search/create/get/update/delete memos, attachments, reactions, relations, spaces).
- **AI (optional)**: provider abstraction in `provider/ai` (OpenAI, Anthropic, Gemini SDKs in `go.mod`); features are speech-to-text `Transcribe` (`server/api/ai_service.go:50`), `SuggestTags` (`server/api/ai_service_tags.go:18`), and embedding-based `SemanticSearchMemos`. Semantic search returns `FailedPrecondition "semantic search is not configured"` when no AI setting exists (`server/api/memo_service_semantic_search.go:37-44`) — core CRUD does not depend on AI.
- **Deployment**: one container, one volume, port 5230 (`scripts/Dockerfile:30-56`, `scripts/compose.yaml`); non-root user; default SQLite file in the data dir (`internal/profile/profile.go:114-120`); `--driver` sqlite | mysql | postgres (`store/db/db.go:19-23`).

```mermaid
flowchart LR
  subgraph Clients
    Web[React web app / PWA]
    PAT[Scripts / bots via PAT]
    Agent[MCP clients]
  end
  subgraph memos[memos — single Go binary]
    MUX[HTTP mux :5230]
    GW[REST gateway /api/*]
    CR[Connect RPC]
    MCP[/mcp tools = OpenAPI allowlist/]
    FS[/file/attachments/]
    SSE[/api/sse/]
    SVC[server/api services]
    FIL[filter: CEL -> SQL]
    EMB[embedding runner - optional]
    WH[webhook dispatcher - async queue 128]
    ST[store + drivers]
  end
  DB[(SQLite default / Postgres / MySQL)]
  OBJ[(Local FS / S3 / DB blobs)]
  AI[(Optional AI provider)]
  HOOK[(User webhook URL)]
  Web --> MUX
  PAT --> MUX
  Agent --> MCP
  MUX --> GW --> SVC
  MUX --> CR --> SVC
  MCP --> GW
  MUX --> FS --> ST
  SVC --> FIL --> ST --> DB
  SVC --> OBJ
  SVC --> WH --> HOOK
  EMB --> AI
  EMB --> ST
```

### 1.3 Capability table

| Capability | Classification | Evidence / notes |
|---|---|---|
| Quick capture (create memo with Markdown content) | Implemented but not tested (code read) | `CreateMemo` `server/api/memo_service.go:24`; `POST /api/memos` `proto/api/memo_service.proto:42-45` |
| Memo metadata: visibility (PRIVATE/PROTECTED/PUBLIC/SPACE), pinned, state (NORMAL/ARCHIVED), location, create/update time | Implemented but not tested (code read) | `proto/api/memo_service.proto:180-191,194-280`; DB `store/migration/sqlite/LATEST.sql` (`memo` table: `visibility`, `pinned`, `row_status`, `payload`) |
| Tags | Implemented but not tested (code read) | Extracted from content, stored in JSON payload: `proto/store/memo.proto:7-13`; output-only field `memo_service.proto:260-261`. No tag table; tags are derived, not first-class entities |
| Computed properties (title, has_link, has_code, has_task_list, has_incomplete_tasks, has_inline_image) | Implemented but not tested (code read) | `proto/store/memo.proto:15-25` |
| Relations (memo → memo REFERENCE), comments (parent memo), reactions | Implemented but not tested (code read) | `memo_relation` table in `LATEST.sql`; `MemoRelation.Type` `memo_service.proto:509-515`; `parent` field `:250-258`; `reaction` table |
| Spaces (shared workspaces, members, invitations) | Implemented but not tested (code read) | `proto/api/space_service.proto:17-140`; `space`, `space_member` tables |
| Search: structured filter (CEL expression → SQL) | Implemented but not tested (code read) | `ListMemosRequest.filter` doc `memo_service.proto:313-330`; engine `filter/engine.go`, `filter/render.go` |
| Search: **true full-text search (FTS index, ranking, stemming)** | Not supported | Content match is rendered as `LIKE` / `ILIKE` with a Unicode-lower fold (`filter/render.go:651-665` `foldedLike`). No FTS5/tsvector anywhere in schema |
| Search: semantic (embeddings) | Requires configuration | `SemanticSearchMemos` `server/api/memo_service_semantic_search.go:23`; needs an AI embedding provider; vectors stored as BLOB in `memo_embedding` (`LATEST.sql`), ranked **in memory** by dot product (`core/memoembedding/index.go:99` `rank`, `memoembedding.go:132` `dot`) — no vector DB |
| Timeline / calendar view | Implemented but not tested (code read) | Server side: time filters `created_ts/updated_ts` (`filter/schema.go:173`), user stats `ListUserStats` (`proto/api/user_service.proto:99`). UI not inspected in depth |
| Saved views | Implemented but not tested (code read) | `CreateMemoView` etc. `server/api/user_service_memo_views.go:128` |
| Attachments; storage in DB, local FS, or S3-compatible | Implemented but not tested (code read) | `StorageType` enum `proto/store/instance_setting.proto:89-97`; `attachment` table with `blob`, `storage_type`, `reference`; S3 driver `provider/storage/s3`; served at `/file/attachments/{uid}` (`server/fileserver/fileserver.go:142`) |
| REST + RPC API with OpenAPI | Implemented but not tested (code read) | `server/api/api.go:126-261`; `proto/gen/openapi.yaml` |
| Personal access tokens | Implemented but not tested (code read) | `server/api/user_service_access_tokens.go:71`; `server/auth/authenticator.go:141` |
| MCP server | Implemented but not tested (code read) | `server/mcp/*`, route test `server/mcp_route_test.go` |
| Webhooks (memo created/updated/deleted, comment created), HMAC-signed (Standard Webhooks headers) | Implemented but not tested (code read) | `server/api/memo_service_webhooks.go:21-36`; `internal/webhook/webhook.go:142-186` (`Post`), SSRF-guarded dialer `:59`. **Delivery is best-effort**: in-memory queue of 128, dropped when full (`webhook.go:38,192-200`); no persistence or retry seen |
| Storage backends SQLite / PostgreSQL / MySQL | Implemented but not tested (code read) | `store/db/db.go:19-23`; per-driver packages; integration tests use testcontainers for Postgres/MySQL/MariaDB (`go.mod`) |
| Import / export (ZIP "Memos Export Format" with JSON records + attachments, conflict policy) | Implemented but not tested (code read) | `core/memoexport/doc.go:1-8`; `ImportMemos` `server/api/user_service_memo_transfer.go:50`; `server/api/user_service_memo_import.go:163`; export route `server/fileserver/fileserver.go:147` |
| Telegram integration | Not supported (removed) | Retired on 2024-04-13: commits `d00e4fdf` "retire telegram plugin" and `cb7886dc` "retire telegram integration in frontend". No `telegram` match in current `.go`/`.proto` files |
| WhatsApp integration | Not supported | No code |
| Reminders / scheduling / due dates | Not supported | No scheduler; only background jobs are indexer + backfill (`server/server.go:170-183`) |
| Tasks | Partially implemented | Only Markdown task-list checkboxes detected as booleans (`has_task_list`, `has_incomplete_tasks`); no task entity, status, due date, or recurrence |
| People / contacts | Not supported | Only instance users and @mentions (`server/api/memo_mention_helpers.go`) |
| Financial records | Not supported | No model |
| Memo revision history | Not supported | No history/revision table in `LATEST.sql`; `UpdateMemo` (`server/api/memo_service.go:349`) overwrites content |
| Works without LLM | Implemented but not tested (code read) | AI is opt-in instance setting; see 1.2 |
| Notifications (in-app inbox, email for mentions/comments) | Implemented but not tested (code read) | `inbox` table; `core/notification/email.go`; these are social notifications, not reminders |

### 1.4 Data model notes

- Core table `memo(id, uid, creator_id, created_ts, updated_ts, row_status, content, visibility, pinned, payload JSON, space_id)`; everything "structured" about a memo is **derived from Markdown content** into `payload` (tags, properties, location). There are no user-defined typed fields.
- Foreign keys are disabled at the SQLite connection level (`_pragma=foreign_keys(0)`, `store/db/sqlite/sqlite.go:61`); referential cleanup is done in application code (`store/*_delete.go`, `*_policy.go`). **Inference**: integrity depends on application logic rather than DB constraints.
- Migrations: versioned per-driver SQL directories (`store/migration/sqlite/26.10 … 26.12`, `LATEST.sql`), applied by `store/migrator.go`; CI has an `upgrade-smoke.yml` workflow.
- Permanent info vs. actionable task: **no distinction** — everything is a memo; a checkbox is the only "actionable" signal.

### 1.5 License and reuse

- MIT → code reuse, forking and embedding are all permitted with attribution.
- **Reuse code**: plausible only if our backend is Go; candidates are the CEL-filter→SQL compiler (`filter/`), the OpenAPI-driven MCP adapter (`server/mcp/`), signed webhook sender (`internal/webhook/`), export container format (`core/memoexport/`).
- **Fork**: not recommended as the product base — the domain (memo-centric, content-derived metadata) is far from obligations/ledger/follow-ups; we would be adding most of the product while tracking a fast-moving upstream with unversioned API churn.
- **Use as external service**: feasible as a notes/capture store behind our API (PAT + REST + webhooks). Cost: two sources of truth, best-effort webhooks, no revision history.
- **Reuse ideas (highest value)**: proto-first API with generated OpenAPI; MCP tools generated from the same OpenAPI and executed in-process with the caller's token; single static binary + SQLite default with Postgres option; AI strictly optional.

### 1.6 Maturity

- 237 `_test.go` files; workflows: `backend-tests.yml`, `frontend-tests.yml`, `proto-linter.yml`, `upgrade-smoke.yml`, `release.yml`.
- Steady commit rate throughout 2025–2026; latest tag `26.12.0-rc.2`.
- Not measured: binary/image size, RSS, test pass rate (nothing was run).

### 1.7 Scenario assessment

| Scenario | Out of the box | Notes |
|---|---|---|
| A — daily reminder until marked paid | Not supported | No scheduler/notifier. Requires custom development entirely outside Memos |
| C — loan with partial repayments and computed balance | Not supported | No ledger; could only be free text |
| F — permanent memory capture without unwanted reminder | Supported (code read) | Memos never creates reminders; capture is the core use case |
| G — retrieval with sources | Partially | Returns the memo itself (resource name `memos/{uid}`, timestamps) as the source; substring or optional semantic search; no answer synthesis, so no inference to confuse with facts |
| I — restart recovery | Not applicable for follow-ups; data durable in SQL DB (WAL). Unverified: in-flight webhook deliveries are in-memory and would be lost (`internal/webhook/webhook.go:38`) |
| J — LLM outage | Supported (code read) | Only semantic search / tag suggestion / transcription degrade |

**Honda HR-V test**: store "HR-V next major maintenance at 45,000 km" as a memo tagged `#car` — yes. Update later — yes, but the previous text is overwritten (no revision history); history must be kept manually (append lines, add comment memos, or a new memo linked by REFERENCE relation). Retrieve months later — yes via `content.contains("HR-V")` / tag filter, with the memo id as source. Facts vs. inference — trivially only stored text is returned. No LLM needed.

### 1.8 Scores (0–5)

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 3 | Solid capture, tags, relations, attachments; LIKE-based search, optional semantic; no revision history, no typed facts |
| Task & obligation management | 1 | Markdown checkboxes only |
| Conditional follow-up engine | 0 | No scheduler or reminders |
| Financial obligations & partial payments | 0 | No model |
| People & relationships | 0 | Users/mentions only |
| API & extensibility | 4 | Proto-defined REST/RPC, OpenAPI, PATs, webhooks, MCP; unversioned paths and best-effort webhooks hold it below 5 |
| Linux/Docker deployment | 5 | Single static binary/container, one volume, SQLite default (by code; not run) |
| Reliability & data integrity | 3 | Mature tests/migrations and 3 DB drivers; FK enforcement off in SQLite, no history; unverified at runtime |
| Resource efficiency | 4 | Go binary + SQLite, no mandatory sidecars; not measured |
| License & reuse compatibility | 5 | MIT |

### 1.9 Open questions

- Actual memory/CPU footprint and image size (needs a run).
- Behaviour of webhook delivery under receiver downtime (code suggests drops; needs a test).
- API stability policy between releases (410 handler suggests past breaking removals).
- Scale limit of in-memory semantic ranking for tens of thousands of memos (benchmark exists: `core/memoembedding/index_bench_test.go`, not run).

---

## 2. Khoj (khoj-ai/khoj)

### 2.1 Summary verdict

An AGPL-3.0 Python (FastAPI + Django ORM) "AI second brain": it indexes files/Notion/GitHub into pgvector, offers semantic search and LLM chat with references, custom agents, LLM-extracted user memories, an MCP **client**, and cron-style "automations" that re-run a chat query and email the result. It is **LLM-centric by design**: creating an automation, running it, deciding whether to notify, and creating memories all call a chat model. It has **no task, obligation, ledger, people or condition-until-done model**, no Telegram, and the WhatsApp bot is not in this repo. The project declared **maintenance mode** on 2026-12-19 and points to a different product (Pipali). Verdict: **do not adopt or fork**; reuse ideas only (reference-carrying retrieval, date/word/file query filters, leader-elected scheduler caveats).

### 2.2 Architecture

- **Stack**: Python ≥3.11.5; FastAPI routers mounted on a Django app (`src/khoj/configure.py:330-355`); Django ORM models (`src/khoj/database/models/__init__.py`), 116 migration files; Next.js web client (`src/interface/web`), Obsidian and Emacs clients.
- **DB**: PostgreSQL with pgvector is mandatory (`docker-compose.yml` `database: pgvector/pgvector:pg15`; `Entry.embeddings = VectorField` `models/__init__.py:803`).
- **Indexing**: per-type processors in `src/khoj/processor/content/{markdown,org_mode,pdf,docx,plaintext,images,notion,github}`; entries chunked to 256 tokens with `RecursiveCharacterTextSplitter` (`processor/content/text_to_entries.py:71-89`); full file text kept in `FileObject.raw_text` (`models/__init__.py:776-781`); content pushed by clients via `PUT/PATCH /api/content` (`routers/api_content.py:75,97`); Notion/GitHub configured via `/api/content/notion|github` (`:171,201`).
- **Embeddings**: local sentence-transformers bi-encoder `thenlper/gte-small` and cross-encoder reranker `mixedbread-ai/mxbai-rerank-xsmall-v1` by default, or a remote inference endpoint (`SearchModelConfig` `models/__init__.py:560-600`); `torch == 2.6.0`, `sentence-transformers == 3.4.1` are hard dependencies (`pyproject.toml:54,57`).
- **Search**: cosine distance in pgvector (`database/adapters/__init__.py:2217` `CosineDistance`), with word/date/file filters applied as `icontains`/regex prefilters (`adapters/__init__.py:2159-2175`; `search_filter/*.py`; `EntryDates` table `models/__init__.py:822-830`) and optional cross-encoder rerank (`search_type/text_search.py:192`). Regex grep over full files for the agent (`adapters/__init__.py:1986-1991`). No BM25/tsvector index.
- **Chat / orchestration**: `POST /api/chat` and websocket `/api/chat/ws` (`routers/api_chat.py:1756,1514`); provider adapters under `processor/conversation/{openai,anthropic,google}`; research loop `routers/research.py`; tools: web search (SearxNG/Serper/Exa/Firecrawl), code sandbox (Terrarium container or E2B; `processor/tools/run_code.py:43,104`), "operator" computer-use container, MCP client (`processor/tools/mcp.py:13` `MCPClient`, stdio + SSE; servers registered in `McpServer` model `models/__init__.py:862-868`).
- **Local LLM**: only through OpenAI-compatible endpoints (Ollama, LM Studio, vLLM) via `OPENAI_BASE_URL` (`docker-compose.yml`). Native llama.cpp support was **removed** on 2025-07-03 (commit `7fde12f2` "Drop native offline chat support with llama-cpp-python").
- **Scheduler**: APScheduler `BackgroundScheduler` in the web process with `django_apscheduler.DjangoJobStore` persistence (`src/khoj/main.py:154-163`), UTC, `misfire_grace_time=60` s, `coalesce=true`; leader election through a `ProcessLock` row with a 12 h max duration (`main.py:165-180`; `adapters/__init__.py:630-662`).
- **Auth**: anonymous single-user mode, Google OAuth, generic OIDC, email magic links; API tokens `KhojApiUser` as Bearer (`models/__init__.py:185-191`; `configure.py:144-165`; token routes `routers/auth.py:178-200`).
- **Deployment** (`docker-compose.yml`): `server` + `database` (pgvector) + `sandbox` (Terrarium) + `search` (SearxNG) + optional `computer`; server image based on `ubuntu:noble` (`Dockerfile:2`), dev entrypoint `python3 src/khoj/main.py` (`Dockerfile:69`), prod via gunicorn (`prod.Dockerfile:68`). Telemetry is on by default and must be disabled with `KHOJ_TELEMETRY_DISABLE=True` (`docker-compose.yml` comment).

```mermaid
flowchart LR
  subgraph Clients
    W[Web app]
    O[Obsidian / Emacs]
    API[API token clients]
  end
  subgraph khoj[khoj server - FastAPI + Django ORM]
    R[Routers /api/*]
    IDX[Content processors + chunker]
    EMB[sentence-transformers bi/cross encoder]
    CHAT[Chat director / research loop]
    MEM[UserMemory extraction - LLM]
    SCH[APScheduler + DjangoJobStore - leader via ProcessLock]
    MCPc[MCP client]
  end
  PG[(Postgres + pgvector)]
  LLM[(LLM: OpenAI / Anthropic / Gemini / OpenAI-compatible local)]
  SX[(SearxNG)]
  TR[(Terrarium sandbox)]
  MAIL[(SMTP / Resend)]
  EXT[(Notion / GitHub)]
  W --> R
  O --> R
  API --> R
  R --> IDX --> EMB --> PG
  EXT --> IDX
  R --> CHAT --> LLM
  CHAT --> PG
  CHAT --> SX
  CHAT --> TR
  CHAT --> MCPc
  CHAT --> MEM --> PG
  SCH -->|POST /api/chat| R
  SCH --> MAIL
  SCH --> PG
```

### 2.3 Capability table

| Capability | Classification | Evidence / notes |
|---|---|---|
| Index Markdown, Org, PDF, DOCX, plaintext, images | Implemented but not tested (code read) | `processor/content/*`; `Entry.EntryType` `models/__init__.py:785-794` |
| Index Notion, GitHub | Requires configuration | `NotionConfig`/`GithubConfig` `models/__init__.py:391-406`; routes `api_content.py:171,201` |
| Chunking + embeddings + pgvector storage | Implemented but not tested (code read) | `text_to_entries.py:71-89`; `Entry.embeddings` |
| Semantic search API with file reference | Implemented but not tested (code read) | `GET /api/search` `routers/api.py:46-66`; results carry `file_path`/`file_name`/`url`/`heading` from `Entry` |
| Keyword / date / file filters | Implemented but not tested (code read) | `search_filter/{word,date,file}_filter.py`; prefilters are `icontains`/regex, not an FTS index |
| LLM chat grounded in notes with references | Requires configuration | Needs a chat model; `api_chat.py:1756` |
| Custom agents (persona, knowledge base, tools) | Requires configuration | `Agent` model `models/__init__.py:264`; `routers/api_agents.py` |
| Persistent user memory ("memories") | Requires configuration | `UserMemory(user, agent, embeddings, raw, search_model)` `models/__init__.py:871-880`; created/deleted by an LLM call (`routers/helpers.py:997` `extract_facts_from_query`, `:1041` `ai_update_memories`); recall = last 7 days + vector search (`adapters/__init__.py:2341,2378-2396`); CRUD API `routers/api_memories.py:18,43,71`; server/user toggles (`models/__init__.py:497-502,532,661`). **No link from a memory to its source message, no history, no type** |
| Automations (scheduled queries) | Requires configuration | See 2.4 — needs a chat model to create and to run; email needs SMTP/Resend |
| REST API + API tokens | Implemented but not tested (code read) | Routers `configure.py:330-355`; `KhojApiUser`. No versioning (single `/api/v1/user` route `api.py:248`); no OpenAPI file checked in (FastAPI can generate one at runtime — unknown whether exposed in non-debug mode) |
| MCP client (use external MCP servers as tools) | Requires configuration | `processor/tools/mcp.py`; `McpServer` model |
| MCP server (expose Khoj to other agents) | Not supported | No server implementation found in `src/khoj` |
| WhatsApp chat | Not supported (in this repo) | Only Twilio Verify OTP over the WhatsApp channel for phone verification (`routers/twilio.py:22-27`, `routers/api_phone.py:16-62`) and a client-id auth path commented "Request from Whatsapp client" (`configure.py:167-175`). Documentation states the bot lives in a separate repo `khoj-ai/flint` and requires a **Khoj Cloud** account (`documentation/docs/clients/whatsapp.md:9-30`). Flint was not inspected; its current status is **unknown** |
| Telegram | Not supported | No code match in `src/` |
| Email (outbound) | Requires configuration | SMTP or Resend: `routers/email.py:33-43,133` `send_task_email` |
| Local LLM via Ollama / OpenAI-compatible | Requires configuration | `docker-compose.yml` `OPENAI_BASE_URL` |
| Native llama.cpp | Not supported (removed 2025-07-03) | commit `7fde12f2` |
| Tasks / obligations / ledger / people | Not supported | No such models among the Django models (`models/__init__.py` class list) |
| Works without an LLM | Partially implemented | `/api/search`, content indexing and file CRUD use only the local embedding model. Chat, memories, automation creation and automation execution require a chat model |

### 2.4 Automations in detail (the only scheduling feature)

Facts:

1. **Creation requires an LLM.** `POST /api/automation` calls `schedule_query(q, …)` (`routers/api_automation.py:71`), which prompts the chat model to produce `crontime`, `query`, `subject` (`routers/helpers.py:621-646`). There is no LLM-free creation path in the API even though the caller supplies `crontime`.
2. **What a job is**: an APScheduler job whose function is `run_with_process_lock(scheduled_chat, …)` with a `CronTrigger.from_crontab(crontime, tz)` and 60 s jitter (`helpers.py:2604-2650`); job metadata is JSON in the job name; job id = `automation_{user.uuid}_{md5(query+crontime)}`.
3. **What a job does**: `scheduled_chat` (`helpers.py:2490-2578`) POSTs the stored query to the server's own `/api/chat`, then asks the model `should_notify(...)` and, if true, emails the formatted response (`send_task_email`) when email is configured; otherwise it just returns the text. **Only output channel: email.** No push/Telegram/WhatsApp delivery, no acknowledgement, no "done" state.
4. **Frequency limits**: minute-level recurrence is rejected (`api_automation.py:89-95`); a run is **skipped if the previous run was < 6 hours ago** (`helpers.py:2508-2511`). So at most ~4 runs/day and no precise retries.
5. **Time zones**: explicit `timezone` parameter, fallback to UTC if invalid (`helpers.py:2595-2601`; commit `276de7e7`, 2026-12-18).
6. **Persistence / restart**: jobs persist in Postgres via `DjangoJobStore`. Misfire grace is 60 s with coalescing (`main.py:159-160`) — **inference**: a run whose fire time passes while the server is down for more than ~60 s is not caught up; it waits for the next cron occurrence.
7. **Leader lock**: scheduler starts *paused* if a `schedule_leader` `ProcessLock` row exists (`main.py:167-170`); the row is removed on graceful shutdown (`main.py:106-111`, `atexit` at `:259` in the gunicorn path) and otherwise only considered stale after `max_duration_in_seconds=43200` (`main.py:173-175`; `adapters/__init__.py:647-658`). At startup the code uses `get_process_lock` (existence check, `main.py:167`), not `is_process_locked` (expiry check). **Inference, needs a kill -9 test**: after an unclean stop the scheduler may stay paused indefinitely or until the stale row is cleaned by some other path — a real risk for scenario I.
8. Failure handling: non-200 from chat → log and return `None` (`helpers.py:2551-2554`); no retry, no user-visible failure record beyond `DjangoJobExecution`.

Conclusion: automations are "scheduled LLM briefings by email", not a follow-up engine. They cannot express "every day until X is marked done", cannot be created or executed during an LLM outage, and have no stop condition other than deletion.

### 2.5 Data model notes

- Knowledge = `Entry` chunks (`raw`, `compiled`, `heading`, `file_path`, `url`, `file_source`, `file_type`, `hashed_value`, `embeddings`) + `FileObject` full text. The unit of truth is a **file the user owns elsewhere**; Khoj is an index over it, not a system of record.
- `UserMemory` is free text + embedding, mutated by LLM "create/delete" decisions (`helpers.py:1062-1069`). It is not auditable (no provenance, no versions).
- `Conversation` stores chat logs as JSON (`models/__init__.py:674`).
- Permanent info vs. actionable task: no task concept. "Automation" is the only time-based object and it is a query, not a commitment.

### 2.6 License and reuse

- AGPL-3.0: modifying and offering it over a network obliges publishing source of the modified work. Using it **unmodified as a separate service over HTTP** is the least entangling option; **copying code into our backend would make our backend AGPL**. For a self-hosted personal project this may be acceptable, but it constrains any future distribution/licensing choice → treat as "ideas only".
- **Fork**: not recommended — maintenance mode, heavy stack (torch, Next.js, Django+FastAPI hybrid), AGPL, and no overlap with the obligation domain.
- **External service**: possible as an optional "ask my documents" sidecar, but pgvector + sentence-transformers directly in our own backend gives the same retrieval with far less surface.
- **Ideas worth reusing**: chunk → `Entry` with file/heading/url provenance returned on every hit; date-aware filtering via an `EntryDates` side table; bi-encoder + optional cross-encoder rerank with distance threshold (`bi_encoder_confidence_threshold`); per-user/server memory on/off switches; and, as a cautionary example, the DB-row leader lock.

### 2.7 Maturity and trajectory

- Tests: ~35 test modules in `tests/` (search, filters, content parsers, automation API `tests/test_api_automation.py`, auth, db lock `tests/test_db_lock.py`), many chat tests need live model keys; workflows `test.yml`, `dockerize.yml`, `pypi.yml`, `run_evals.yml`.
- Commit rate (fact, `git log`): 45–180/month through 2025-08; then 10 (2025-09), 3 (2025-10), 42, 22, 5, 9, 25 (2026-03), **0 in 2026-04/05**, 10 (2026-06), 0 (2026-07), 2 (2026-08), 0 (2026-09–11), then 87 in 2026-12 (a clean-up burst merging community PRs and cutting 2.0.0).
- Version line: `2.0.0-beta.1` 2025-07-06 → `2.0.0-beta.28` 2026-03-26 → `2.0.0` 2026-12-19.
- Announcements in repo: Khoj Cloud deprecation banner added 2026-03-25 (commit `f7bce489`), removed again in `7c7e299c` (2026-12-19); README now says "**Project status:** Khoj is in **maintenance mode**" and redirects to "Pipali" (`README.md`, commit `5eddd3ab`); desktop app builds disabled (`830f8955`); 2.0.0 adds self-host-oriented items: generic OIDC (`79d1856c`), SMTP email (`f240f557`), auto-generated secret key (`33101b08`), Python 3.10 dropped (`085cf76f`).
- **Inference**: 2.0.0 is a "final, self-hostable" release; expect security/dependency fixes at best.

### 2.8 Scenario assessment

| Scenario | Out of the box | Notes |
|---|---|---|
| A — daily reminder until marked paid | Not supported | A daily cron automation can email an LLM-written message, but there is no "paid" state, no stop condition, the LLM decides whether to notify (`should_notify`), and email is the only channel. Custom development required |
| C — loan with partial repayments, computed balance | Not supported | No ledger; an LLM summing chat text is not an authoritative balance |
| F — permanent memory capture without unwanted reminder | Partially | Indexing a note or an LLM-extracted memory creates no reminder; but "capture" is either a file upload or an LLM side effect of chat (non-deterministic) |
| G — retrieval with sources | Partially | `/api/search` returns chunks with file references (good). Chat answers cite references but mix stored text with generation; `UserMemory` items have no source reference |
| I — restart recovery | Partially | Jobs persisted in Postgres; missed fires beyond 60 s are skipped; possible stale leader lock after crash (see 2.4 #7) — needs a kill test |
| J — LLM outage | Not supported for assistant features | Search/indexing survive; chat, memory, automation creation and execution fail (execution logs an error and sends nothing, `helpers.py:2551-2554`) |

**Honda HR-V test**: (a) as a Markdown note pushed to `/api/content` — stored, searchable semantically, returned with file path as source; updating = re-uploading the file (old chunks replaced by hash; no history in Khoj — history lives in the user's file/VCS). (b) told in chat — an LLM may or may not extract "HR-V major maintenance due at 45,000 km" into `UserMemory`; later updates are LLM delete+create with no audit trail and no source link. Distinguishing stored fact from inference: only in path (a) via `/api/search`. Without an LLM: path (a) search only.

### 2.9 Scores (0–5)

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 3 | Good document retrieval with provenance; "memories" are opaque LLM-managed text; not a system of record |
| Task & obligation management | 0 | No model |
| Conditional follow-up engine | 1 | Persistent cron automations exist but are LLM-dependent, email-only, ≥6 h apart, with no completion condition |
| Financial obligations & partial payments | 0 | No model |
| People & relationships | 0 | No model |
| API & extensibility | 3 | Broad REST API with bearer tokens and MCP client; unversioned, query-param style, no MCP server |
| Linux/Docker deployment | 3 | Compose provided; 3–4 containers plus model downloads; not run |
| Reliability & data integrity | 2 | Maintenance mode; in-process scheduler with fragile leader lock; LLM in critical paths |
| Resource efficiency | 2 | torch + sentence-transformers + Postgres + SearxNG + sandbox; not measured |
| License & reuse compatibility | 2 | AGPL-3.0: service use fine, code reuse contaminates |

### 2.10 Open questions

- State and license of `khoj-ai/flint` (WhatsApp bot) and whether it works against a self-hosted server — not inspected.
- Real RAM/disk footprint with default embedding models (needs a run).
- Whether the schedule-leader lock self-heals after `kill -9` (needs a test).
- Whether FastAPI `/docs`/OpenAPI is exposed in production mode.

---

## 3. Letta (letta-ai/letta, formerly MemGPT)

### 3.1 Summary verdict

The repository's `main` branch is now a landing page; the Python "Letta V1 API server" was **retired and archived** in 2026 and its maintainers state (in the repo's `AGENTS.md` and `README.md`) that the archive branch, old packages and the `letta/letta` Docker image are unsupported, receive no security fixes, and should not be used for new applications. Active development moved to a different, Node-based product (`letta-ai/letta-code`: agent harness, terminal UI, "App Server", channels) which is **outside this workstream and was not inspected**.

The archived server (read on `origin/archive`, v0.16.8) is a capable **agent-state server**: memory blocks pinned in the prompt, archival passages with vector search, message history, tools with sandboxing, MCP client, REST API. Its memory model is designed for **agent context continuity**, written and read by an LLM through tool calls. It is **not** an authoritative record store, has no tasks/obligations/ledger, and its only scheduler polls LLM batch jobs. Verdict: **do not adopt; reuse concepts** (a small, always-in-context "profile" block with history; separate searchable archive; identities) inside our own relational model.

### 3.2 Trajectory (facts from git)

- Commits/month: 189–629 through 2026-03 (188 in 2026-03), then **3, 1, 2, 2, 4, 2, 2** for 2026-04…10.
- Last feature-level code commits: 2026-03-30/31 (`f0364bc0`, `de639980` "bump 0.16.7"); last code change on archive: `11315357` 2026-05-14 (security fix: JSON instead of pickle for sandbox→server transport); tag `0.16.8` at that date.
- `b76da909` 2026-07-03: README switched to "Letta Agent SDK", AGENTS.md deprecation notice added.
- Branch `origin/overlord/LET-9915-docker-eol-release`, commit `75b27476` 2026-07-21 "secure the final Docker EOL release".
- `87fd37aa` 2026-08-15 "chore: archive the legacy server repository" — deletes the source tree from `main`.
- `main:AGENTS.md` (repo text, quoted as evidence of status): "The code on `archive` is unsupported, receives no fixes or security updates, and does not represent current Letta. The old `letta/letta` Docker image and the Python server packages associated with that code are retired as well."

### 3.3 Architecture of the archived server (all paths on `origin/archive`)

- **Stack**: Python 3.11–3.13 (`pyproject.toml:10`), FastAPI REST server (`letta/server/rest_api/routers/v1/*.py`), SQLAlchemy ORM (`letta/orm/*`), 167 Alembic migrations (`alembic/versions`).
- **DB**: PostgreSQL + pgvector when `LETTA_PG_URI` is set, otherwise SQLite fallback (`letta/settings.py:492-493` `database_engine`); passage embeddings are `pgvector Vector(MAX_EMBEDDING_DIM)` on Postgres or a custom `CommonVector` column on SQLite (`letta/orm/passage.py:34-40`; SQLite vector helpers `letta/orm/sqlite_functions.py`). Optional Redis, ClickHouse (traces), Turbopuffer/Pinecone toggles (`letta/settings.py:317-318,357-375,435,442`).
- **Memory model**:
  - *Core memory blocks*: `Block(label, value, limit, description, read_only, metadata_, version, current_history_entry_id)` (`letta/orm/block.py:20-56`), default limit 100,000 chars (`letta/constants.py:435`); attached to agents (`blocks_agents`), identities, groups; rendered into the system prompt each step. Versioned with `BlockHistory(sequence_number, value, actor_type, actor_id)` (`letta/orm/block_history.py:12-46`) and checkpoint/undo/redo (`letta/services/block_manager.py:842,952,1004`).
  - *Archival memory*: `ArchivalPassage(text, embedding, metadata_, tags)` in an `Archive` shareable between agents (`letta/orm/passage.py:76-82`, `letta/orm/archive.py`, `archives_agents.py`); `SourcePassage` for uploaded files (`passage.py:48-53`).
  - *Recall memory*: every message persisted (`letta/orm/message.py`), searchable with modes `vector | fts | hybrid | timestamp` (`letta/services/message_manager.py:1143-1162`); summarisation/compaction on context overflow (`letta/services/summarizer/`).
  - *Agent-facing tools*: `core_memory_append/replace`, `memory_replace/insert/apply_patch/rethink`, `archival_memory_insert/search`, `conversation_search` (`letta/functions/function_sets/base.py:87-520`). **The LLM decides what to write and when.**
  - A git-backed "memfs" memory repository also exists (`letta/services/memory_repo/`, `block_manager_git.py`).
- **Agent state**: persisted `Agent` rows + tools, blocks, sources, identities relations (`letta/orm/agent.py`, join tables); export/import of agent files (`routers/v1/agents.py:295,464`); runs/steps/jobs tables (`orm/run.py`, `step.py`, `job.py`).
- **Tools**: custom Python tools stored in DB (`orm/tool.py`), executed in sandboxes `local | e2b | modal` (`letta/schemas/enums.py:263-265`; `letta/services/tool_sandbox/*`); MCP **client** with stdio, SSE, streamable HTTP and OAuth (`letta/services/mcp/*`, `orm/mcp_server.py`, `routers/v1/mcp_servers.py`); multi-agent tools; "sleeptime" background memory agents (`letta/schemas/agent.py:49,143`).
- **API**: `/v1/agents` (CRUD, core-memory blocks, archival-memory, messages sync/stream/async, tools, sources/folders — `routers/v1/agents.py:124-2518`), `/v1/blocks`, `/v1/archives`, `/v1/identities`, `/v1/tools`, `/v1/runs`, `/v1/mcp-servers`, OpenAI-compatible `chat_completions.py`. SDKs were generated with Fern (`fern/` directory; SDK source not in this repo).
- **Scheduler**: APScheduler with a Postgres advisory-lock leader election, used for exactly one job — `poll_running_llm_batches` on an interval (`letta/jobs/scheduler.py:25-72`). No route in `routers/v1` schedules agent invocations (grep for "schedule" returned nothing relevant). **Scheduled/delayed agent messages: Not supported in the OSS server.**
- **Webhooks**: step-completion webhook (`letta/services/webhook_service.py`, `WEBHOOK_SETUP.md`).
- **Deployment** (`compose.yaml`): `letta_db` (`ankane/pgvector:v0.5.1`) + `letta_server` (`letta/letta:latest`, ports 8283/8083) + `letta_nginx`. The image is declared retired.

```mermaid
flowchart LR
  C[Client / SDK] --> API[FastAPI /v1/*]
  subgraph letta[Letta V1 server - archived]
    API --> AM[Agent loop]
    AM --> CTX[Context compiler: system + core blocks + recent messages]
    AM --> TOOLS[Tool executor]
    TOOLS --> SB[Sandbox: local / E2B / Modal]
    TOOLS --> MCPc[MCP client]
    TOOLS --> MEMT[Memory tools: block edit, archival insert/search, conversation search]
    AM --> SUM[Summarizer / sleeptime agent]
    SCH[APScheduler - LLM batch polling only]
  end
  CTX --> LLM[(LLM provider)]
  MEMT --> PG[(Postgres + pgvector  or SQLite)]
  AM --> PG
  SCH --> PG
  EMB[(Embedding provider)] --- MEMT
```

### 3.4 Capability table (archived V1 server)

| Capability | Classification | Evidence / notes |
|---|---|---|
| Core memory blocks, editable by agent and API | Implemented but not tested (code read) | `orm/block.py:20-56`; `routers/v1/agents.py:1206-1369`; `routers/v1/blocks.py` |
| Block version history / undo-redo | Implemented but not tested (code read) | `orm/block_history.py`; `services/block_manager.py:842-1004`. Whether every agent edit automatically checkpoints is **unknown** (needs tracing/test) |
| Archival memory with vector search | Requires configuration | Needs an embedding provider; `orm/passage.py:76`; `routers/v1/agents.py:1459-1556`; `function_sets/base.py:164,194` |
| Recall memory (message history, hybrid search) | Requires configuration | `services/message_manager.py:1143-1162`; hybrid/FTS depend on optional backends (`settings.py:442-445` `use_tpuf`, `embed_all_messages`) — exact behaviour on plain Postgres **unknown** |
| Agent state persistence (Postgres or SQLite) | Implemented but not tested (code read) | `settings.py:492-493`; Alembic migrations |
| Custom tools + sandboxing | Implemented but not tested (code read) | `services/tool_sandbox/{local,e2b,modal}_sandbox.py` |
| MCP client | Implemented but not tested (code read) | `services/mcp/*` |
| MCP server | Not supported | None found |
| REST API | Implemented but not tested (code read) | `routers/v1/*` |
| SDKs (Python/TypeScript) | Documented but not verified | Fern config in `fern/`; SDK code lives elsewhere and targets the retired API |
| Identities (external users with typed properties, attachable to agents/blocks) | Implemented but not tested (code read) | `orm/identity.py:35-39`; `routers/v1/identities.py:25-195` |
| Scheduled / delayed agent invocation | Not supported | Only `poll_llm_batches` job (`jobs/scheduler.py:64-72`) |
| Telegram / WhatsApp / Slack channels | Not supported (in this repo) | Channels are described for the successor product in `main:README.md`; not in the archived server |
| Tasks, obligations, ledger | Not supported | No such ORM models (`letta/orm` listing) |
| Works without an LLM | Partially implemented | Blocks/passages can be read and written directly through REST as plain storage; passage insert/search needs an embedding model; the agent itself is the LLM |
| Maintained / supported | Not supported | Archived; see 3.2 |
| Successor "App Server" (`letta-ai/letta-code`) capabilities | Unknown | Different repository; not inspected |

### 3.5 KEY QUESTION — adopt Letta memory, or own relational model + search?

**Recommendation: own domain-specific relational model plus full-text and (optional) semantic search. Do not adopt Letta as memory infrastructure.**

Reasons, each tied to evidence:

1. **Wrong authority model.** Letta memory is mutated by LLM tool calls (`core_memory_replace`, `memory_rethink`, `archival_memory_insert`, `function_sets/base.py:164-520`). Core blocks are free-text strings with a character limit (`orm/block.py:44-45`); passages are free text + JSON metadata (`orm/passage.py:28-32`). There are no typed entities, no constraints, no transactions over amounts. A balance "remembered" in a block is whatever the model last wrote — unsuitable for scenario C, where the balance must be **computed from an append-only ledger**.
2. **The requirement "AI is never required for core logic" is inverted.** In Letta the LLM is the write path. Using only its REST storage without the agent reduces it to a text-blob table with vectors — which Postgres + pgvector gives us directly with our own schema.
3. **No scheduling or follow-up primitives** (3.3 Scheduler) and no task/obligation concept; all of scenarios A/C/I would be custom anyway.
4. **Retired code.** No fixes or security updates (`main:AGENTS.md`); the successor is a different architecture (Node CLI/App Server) with an optional vendor cloud. Building on either the archive or a moving successor adds risk without covering our domain.
5. **Provenance.** Block edits have history (`BlockHistory` with actor), which is good, but neither blocks nor passages link a stored statement to the user utterance or document that justified it; "fact vs. inference" is not modelled.

What Letta's design **is** good for, and what to borrow as ideas:

- *Agent persona / working-context continuity*: a small, bounded, always-in-prompt profile ("about the user", "assistant preferences") — maps to a `profile_notes` table we own, optionally with a char budget.
- *Two-tier recall*: pinned summary + searchable archive + raw message log (`core` / `archival` / `recall`) — maps to: canonical records (authoritative) → derived search index (FTS + embeddings) → conversation log.
- *Versioned memory edits with actor attribution* (`BlockHistory.actor_type/actor_id`, `sequence_number`) — directly applicable to our "update a fact later with history" requirement.
- *Identities with typed properties attachable to memory* — a hint for the people model, though far thinner than a CRM.
- *Advisory-lock leader election for an in-process scheduler* (`jobs/scheduler.py:47`) — a cleaner pattern than Khoj's lock row (session-scoped lock is released automatically when the connection dies).

What it is **not**: an authoritative structured record store, a ledger, a reminder engine, or a people/relationship system.

### 3.6 License and reuse

- Apache-2.0: permissive, patent grant; copying patterns or code is legally fine. The maintainers' request not to build on the archive is a support statement, not a licence term — but it is a strong maintenance-risk signal.
- **Reuse code**: no (retired, large, agent-centric). **Fork**: no. **External service**: no (retired image; successor not evaluated). **Reuse ideas**: yes (3.5).

### 3.7 Maturity

- Archived tree contains 119 entries under `tests/`, extensive CI workflows before deletion (`core-unit-test.yml`, `core-unit-sqlite-test.yaml`, `alembic-validation.yml`, `docker-integration-tests.yaml` — listed in the deletion commit `87fd37aa`).
- High historical velocity, then abrupt stop (3.2). Heavy optional infrastructure hooks (Temporal, ClickHouse, Redis, Turbopuffer, Modal) indicate a cloud-first codebase.

### 3.8 Scenario assessment (archived server)

| Scenario | Out of the box | Notes |
|---|---|---|
| A — daily reminder until marked paid | Not supported | No scheduler for agent/user notifications; no channels |
| C — loan with partial repayments, computed balance | Not supported | Could only be LLM-maintained text; not authoritative |
| F — permanent memory capture without unwanted reminder | Partially | Agent can store to blocks/archival; never reminds; capture is LLM-mediated unless REST is used directly |
| G — retrieval with sources | Partially | Passage/message search returns stored text with ids/timestamps; no provenance to the originating statement; answers are generated |
| I — restart recovery | Partially | Agent state durable in DB; nothing scheduled to recover |
| J — LLM outage | Not supported | The agent is the LLM; only raw REST reads/writes of blocks keep working |

**Honda HR-V test**: an agent told the fact may write it into a core block or archival passage (model decision). Update later: block edit (history available via `BlockHistory`) or a new passage (old one remains unless deleted — contradictory passages are possible). Retrieval months later: via agent answer (generated; may blend inference) or `GET /v1/agents/{id}/archival-memory` search (stored text). No source reference to the original conversation turn. Without an LLM: only direct REST access.

### 3.9 Scores (0–5) — archived V1 server

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 3 | Well-designed agent memory tiers with block history; LLM-mediated, free-text, no provenance |
| Task & obligation management | 0 | No model |
| Conditional follow-up engine | 0 | Scheduler only polls LLM batch jobs |
| Financial obligations & partial payments | 0 | No model; LLM text is not a ledger |
| People & relationships | 1 | `Identity` with properties only |
| API & extensibility | 3 | Rich REST API, tools, MCP client — but the API is retired |
| Linux/Docker deployment | 2 | Compose exists; Docker image declared end-of-life |
| Reliability & data integrity | 1 | Archived, no security updates; LLM in the write path |
| Resource efficiency | 2 | Python server + Postgres/pgvector, many optional heavy services; not measured |
| License & reuse compatibility | 4 | Apache-2.0; practical reuse limited by retirement |

### 3.10 Open questions

- What the successor (`letta-ai/letta-code` App Server) offers for self-hosting, storage, scheduling and channels, and under what licence — **not inspected**; would need its own due-diligence pass if an agent harness is ever wanted.
- Whether agent-initiated block edits are always checkpointed to `BlockHistory`.
- Behaviour of `fts`/`hybrid` message search on plain Postgres without Turbopuffer.

---

## 4. Cross-repo comparison

### 4.1 Scores

| Dimension | Memos | Khoj | Letta (archived V1) |
|---|---|---|---|
| Personal memory & retrieval | 3 | 3 | 3 |
| Task & obligation management | 1 | 0 | 0 |
| Conditional follow-up engine | 0 | 1 | 0 |
| Financial obligations & partial payments | 0 | 0 | 0 |
| People & relationships | 0 | 0 | 1 |
| API & extensibility | 4 | 3 | 3 |
| Linux/Docker deployment | 5 | 3 | 2 |
| Reliability & data integrity | 3 | 2 | 1 |
| Resource efficiency | 4 | 2 | 2 |
| License & reuse compatibility | 5 | 2 | 4 |

All scores are from code reading; none reflects a runtime test.

### 4.2 Permanent information vs. actionable tasks

| | How it distinguishes | Consequence for us |
|---|---|---|
| Memos | It does not; everything is a memo, a checkbox is the only action marker | Good default for scenario F (never nags), nothing for A |
| Khoj | Knowledge (`Entry`), LLM memories (`UserMemory`) and automations (cron query) are separate tables, but an automation is a query, not a commitment | No obligation semantics |
| Letta | Memory tiers only; no task concept | No obligation semantics |

**Finding**: none of the three models an obligation with a completion condition. The "capture is permanent, reminders are explicit and separate" rule (scenario F) must be a property of **our** domain model: a `memory_item`/`fact` type with no follow-up policy unless one is attached.

### 4.3 Scenario matrix (out of the box)

| Scenario | Memos | Khoj | Letta V1 |
|---|---|---|---|
| A daily until paid | No | No (LLM email briefing only) | No |
| C partial repayments + balance | No | No | No |
| F capture without reminder | Yes (code read) | Partial | Partial |
| G retrieval with sources | Partial (memo = source) | Partial (file refs; memories unsourced) | Partial |
| I restart recovery | n/a (no jobs); data durable | Partial; leader-lock risk | n/a |
| J LLM outage | Yes | No (assistant features) | No |

### 4.4 Decisions and rejected alternatives (this workstream)

| Decision | Basis |
|---|---|
| Reject Khoj as foundation or fork | Maintenance mode (`README.md`, `5eddd3ab`); AGPL; LLM in every scheduling path (2.4); no domain overlap |
| Reject Letta as memory infrastructure | Retired/archived (3.2); LLM-authored free-text memory unsuitable for authoritative records (3.5) |
| Reject Memos as foundation; keep as optional notes sidecar and as a pattern source | No tasks/scheduler/people/ledger/history (1.3); strong API/MCP/deployment patterns (1.2) |
| Own the memory model: typed records + revision history + provenance, with Postgres FTS and optional pgvector as *derived* indexes | None of the three provides typed, versioned, source-linked facts; all three converge on "text + embedding" which is cheap to build |
| Scheduler must be LLM-free, persistent, with explicit misfire/catch-up and a crash-safe leader mechanism | Khoj's design shows the failure modes (2.4 #1, #6, #7); Letta's advisory-lock pattern is the safer idea |
| MCP server should be generated from the same API contract as REST | Memos pattern (`server/mcp/README.md`) |

### 4.5 Technical risks noted

- Integrating Memos as a sidecar creates dual sources of truth and relies on droppable webhooks.
- Any design that lets an LLM write "memories" directly (Khoj `UserMemory`, Letta blocks) loses auditability; if we add AI extraction it should propose typed records that pass through the same deterministic API, with provenance and a `source = inferred|stated` flag.
- AGPL contamination if Khoj code is copied.

### 4.6 Consolidated open questions

1. Runtime footprint of all three (none run).
2. Khoj scheduler behaviour after unclean shutdown.
3. Status/licence of `khoj-ai/flint` and `letta-ai/letta-code` (out of scope here).
4. Memos API stability guarantees across releases.
