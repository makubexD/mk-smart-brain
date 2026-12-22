# Notebook 01 — OpenJarvis and OpenUltron

Workstream: technical due diligence of two repositories as candidate foundations for a
self-hosted, API-first "personal memory + obligations + follow-up" platform.

- Date of inspection: 2026-12-22
- Method: static analysis of local clones (source, schemas, routes, tests, deploy files, LICENSE),
  `git log`, a normalised tree comparison between the two clones, and one small local run of the
  OpenJarvis task scheduler. READMEs and docs were not used as evidence.
- Evidence format: `path:line` relative to each repo root.

| Repo | Commit inspected | Commits | First commit | Contributors (git author names) |
|---|---|---|---|---|
| open-jarvis/OpenJarvis | `7a012dd` (2026-12-22) | 1476 | 2026-03-12 "init commit" | 172 names; top: Jon Saad-Falcon 506, github-actions[bot] 256, Elliot Slusky 128 |
| codeWithNitish01/OpenUltron | `6edf1e4` (2026-12-22) | 121 | 2026-11-28 "Open Ultron: local-first voice AI assistant, built on OpenJarvis" | about 20 names; several are one person (Nitish / Nitish Singh / codeWithNitish01 = 67 commits) |

Classification vocabulary used below (exactly one per capability): Implemented and verified /
Implemented but not tested / Documented but not verified / Partially implemented /
Requires configuration / Requires a plugin / Requires custom development / Not supported / Unknown.

"Implemented and verified" is used only for what was executed locally (section 1.9).

---

# Part 1 — OpenJarvis

## 1.1 Summary verdict

**Facts**

- OpenJarvis is an agent framework and local-inference harness (Python package plus a mandatory
  Rust extension, React/Tauri front end). Its centre of gravity is agents, evals, learning and
  telemetry: `evals/` 37k lines, `agents/` 24k, `cli/` 18k, `tools/` 15k, `learning/` 15k,
  `connectors/` 14k, `server/` 12k, versus `memory/` 988 lines and `scheduler/` 864 lines.
- It has no domain model for tasks, obligations, money, repayments or people. Every table found
  stores either agent state, scheduled prompts, text chunks or approvals (section 1.4).
- Its scheduler runs a stored *prompt* through an agent. There is no notification path that does not
  pass through `system.ask()` (`src/openjarvis/scheduler/scheduler.py:238`).
- `pyproject.toml:19` declares "Development Status :: 3 - Alpha".

**Assessment**

OpenJarvis is a credible *optional AI layer* (provider abstraction, tool executor, MCP client,
channels, approval queue, security scanners). It is not a foundation for the obligation ledger or
the follow-up engine, and forking it to hold that logic would put deterministic core logic inside
an LLM-agent codebase that changes daily. Recommended use: run it as an external service behind our
own backend, or reuse ideas and small Apache-2.0 modules (channel adapters, approval store pattern).

## 1.2 Architecture

```mermaid
flowchart TB
  subgraph Clients
    UI[React SPA / Tauri desktop]
    CLI[jarvis CLI]
    EXT[External app: HTTP + Bearer key]
    CH[Channels: Telegram, WhatsApp Cloud API, WhatsApp Baileys, Slack, email, ...]
  end
  subgraph Server["FastAPI server (jarvis serve)"]
    AUTH[AuthMiddleware: single API key]
    OAI["/v1/chat/completions, /v1/models"]
    MA["/v1/managed-agents/*"]
    MEMR["/v1/memory/store|search|index"]
    APPR["/v1/approvals/*"]
    WH["/webhooks/twilio|whatsapp|bluebubbles|sendblue"]
    CONN["/v1/connectors/*"]
  end
  subgraph Core
    AG[Agents: simple, orchestrator, native_react, operative, proactive, deep_research ...]
    TE[ToolExecutor: capabilities, taint, confirmation, timeout]
    REG[Registries: Engine, Tool, Memory, Channel, Connector, Skill ...]
    MCPC[MCP client: stdio + streamable HTTP]
    SEC[Security: injection scanner, PII/secret scanner, SSRF, audit]
  end
  subgraph Background
    AS[AgentScheduler: in-memory next_fire, 1 s tick]
    TS[TaskScheduler: SQLite, 60 s poll, off by default]
    MS[MemoryService: LLM fact extraction thread]
    CS[Connector sync scheduler]
  end
  subgraph Storage["~/.openjarvis (SQLite files + JSONL)"]
    SDB[(scheduler.db)]
    ADB[(managed agents db)]
    MDB[(memory.db: documents + FTS5, via Rust)]
    KDB[(knowledge_chunks + FTS5 + embeddings)]
    FACTS[(facts JSONL, cap 1000)]
    APDB[(approval store)]
  end
  subgraph Inference
    OLL[Ollama / llama.cpp / vLLM / MLX / NIM]
    CLOUD[OpenAI, Anthropic, Google, LiteLLM]
  end
  UI --> AUTH
  EXT --> AUTH
  CLI --> Core
  CH --> WH
  AUTH --> OAI & MA & MEMR & APPR & CONN
  OAI --> AG
  MA --> AS --> AG
  TS --> AG
  AG --> TE --> MCPC
  AG --> Inference
  TE --> SEC
  TS --- SDB
  MA --- ADB
  MEMR --- MDB
  CONN --- KDB
  MS --- FACTS
  APPR --- APDB
```

Layers, from code:

| Layer | What exists | Evidence |
|---|---|---|
| Database | SQLite files only, one per subsystem, schema created inline with `CREATE TABLE IF NOT EXISTS`; no migration framework (additive `ALTER TABLE` list in one store) | `src/openjarvis/scheduler/store.py:10-36`, `src/openjarvis/agents/manager.py:24-91`, `src/openjarvis/connectors/store.py:28-67`, `src/openjarvis/tools/approval_store.py:160-185` |
| API | FastAPI; routers under `/v1/*`, `/api/*`, `/webhooks/*` | `src/openjarvis/server/api_routes.py:77,204,402,559,597`, `src/openjarvis/server/agent_manager_routes.py:1651,2380`, `src/openjarvis/server/webhook_routes.py:103` |
| Workers | Daemon threads inside the server process; no external queue or broker | `src/openjarvis/scheduler/scheduler.py:115-118`, `src/openjarvis/agents/scheduler.py:168-181`, `src/openjarvis/memory/service.py:149` |
| Scheduler | Two independent schedulers (section 1.5) | as above |
| Integrations | 33 channel modules, 38 connector modules, registered through typed registries | `src/openjarvis/channels/`, `src/openjarvis/connectors/`, `src/openjarvis/core/registry.py:101-161` |
| Memory | Four separate stores (section 1.4) | `src/openjarvis/memory/store.py`, `src/openjarvis/tools/storage/`, `src/openjarvis/connectors/store.py` |
| AI orchestration | `BaseAgent` / `ToolUsingAgent`, `ToolExecutor`, engines behind `InferenceEngine` | `src/openjarvis/agents/_stubs.py:44,404`, `src/openjarvis/tools/_stubs.py:182`, `src/openjarvis/engine/` |
| Deployment | Multi-stage Dockerfile (Node build, Rust 1.89 build, Python 3.12 slim runtime, non-root uid 10001), compose with Ollama, hardened systemd unit, launchd, Windows service | `deploy/docker/Dockerfile`, `deploy/docker/docker-compose.yml`, `deploy/systemd/openjarvis.service` |

## 1.3 Capability table

| Capability | Classification | Evidence and notes |
|---|---|---|
| Agent architecture (base classes, multiple agent types, loop guard, managed agents with ticks) | Implemented but not tested | `agents/_stubs.py:44,404`; `agents/manager.py:24-91`; `agents/executor.py:209` (`execute_tick`), retry on `RetryableError` at `agents/executor.py:316-342` |
| Persistent memory: extracted facts | Implemented but not tested | JSONL file, atomic rewrite, dedupe by lowercase text, **cap `max_facts=1000` with oldest-first eviction** (`memory/store.py:218-242`, `memory/store.py:339-346`). Extraction needs an LLM (`memory/extractor.py:33-55`) |
| Persistent memory: document store with FTS5 | Requires a plugin | `tools/storage/sqlite.py:29-76`. The Rust extension `openjarvis_rust` is mandatory, "there is no Python fallback" (`tools/storage/sqlite.py:46-56`, `tools/storage/_stubs.py:17-24`). Plugin here means the native wheel built with maturin |
| Retrieval backends: BM25, FAISS dense, ColBERT, hybrid | Requires a plugin | Optional extras `memory-faiss`, `memory-colbert`, `memory-bm25` in `pyproject.toml`; modules `tools/storage/{bm25,faiss_backend,colbert_backend,hybrid}.py` |
| Knowledge store for connector data (chunks, FTS5, embeddings, source/author/timestamp/url) | Implemented but not tested | `connectors/store.py:28-67` (schema), FTS triggers `connectors/store.py:70-98`, soft delete column `deleted_at` |
| Knowledge graph (generic entities / relations) | Implemented but not tested | `tools/storage/knowledge_graph.py:66-90`; tools `kg_add_entity`, `kg_add_relation`, `kg_query`, `kg_neighbors` in `tools/knowledge_tools.py:14-233` |
| Structured personal records (typed, validated, versioned) | Not supported | No such table or model found; all memory is free text or JSON `properties` |
| Tool registry | Implemented but not tested | `core/registry.py:20-95,121`; `ToolSpec` with `requires_confirmation`, `required_capabilities` at `tools/_stubs.py:120-131` |
| Skills architecture | Implemented but not tested | `skills/parser.py:1-12` (frontmatter manifest, strict + tolerant pass), `skills/security.py` (dangerous capabilities `shell:execute`, `network:listen`, `filesystem:write`), REST `api_routes.py:559`. Skill execution semantics not traced in depth |
| MCP client | Implemented but not tested | `mcp/client.py:14-135`; transports stdio and streamable HTTP at `mcp/transport.py:61,261`; config loader `mcp/loader.py`; loaded by `cli/serve.py:406-411`; 12 test files in `tests/mcp/` |
| MCP server | Partially implemented | `mcp/server.py:43-336` handles `initialize`, `tools/list`, `tools/call`, but the only construction site is in-process (`system/builder.py:480`, `mcp/transport.py:43` `InProcessTransport`). No stdio or HTTP entry point was found in `cli/` or `server/`. A Rust crate `rust/crates/openjarvis-mcp` exists; no listener found in it |
| Telegram channel | Requires configuration | `channels/telegram.py:25-456`; long polling via python-telegram-bot (`channels/telegram.py:72-105,345`), `allowed_chat_ids` allow-list (`channels/telegram.py:398-404`), `drop_pending_updates=True` (messages sent while the server was down are dropped) |
| WhatsApp, official Meta Cloud API | Requires configuration | Outbound `channels/whatsapp.py:86` (`graph.facebook.com/v21.0/{phone_number_id}/messages`), **text type only, no template messages** (`channels/whatsapp.py:91-96`), failures swallowed and returned as `False` (`channels/whatsapp.py:104-115`). Inbound webhook with verify token and `X-Hub-Signature-256` HMAC (`server/webhook_routes.py:304-338`) |
| WhatsApp, unofficial (Baileys web protocol) | Requires configuration | `channels/whatsapp_baileys.py:1-60`; Node subprocess, `@whiskeysockets/baileys ^7.0.0-rc.9` (`channels/whatsapp_baileys_bridge/package.json`). Unofficial protocol, account-ban risk, release-candidate dependency |
| Email (channel and connectors) | Requires configuration | `channels/email_channel.py`, `channels/gmail.py`, `connectors/gmail.py`, `connectors/gmail_imap.py`, `connectors/imap.py`, `connectors/outlook.py`. Present; behaviour not traced |
| Calendar | Partially implemented | Google Calendar connector syncs events into the knowledge store and can accept/decline (`connectors/gcalendar.py:318,442,459`). No event-creation function found in that file. Apple Calendar tools are read/search (`tools/apple_calendar.py:14,56`) |
| Contacts / people | Partially implemented | `connectors/gcontacts.py`, `connectors/apple_contacts.py` ingest contacts as text chunks; no person entity with relationship history |
| Scheduled agent workflows: TaskScheduler | Implemented and verified | SQLite-persistent cron / interval / once (`scheduler/scheduler.py:77-333`, `scheduler/store.py`). Verified locally, see 1.9. **Disabled by default** (`core/config.py:1569-1574`, `enabled: bool = False`); `jarvis serve` does not start it; started by `jarvis scheduler start` (`cli/scheduler_cmd.py:305-313`) |
| Scheduled agent workflows: AgentScheduler (managed agents) | Implemented but not tested | Started by the server (`cli/serve.py:701-713`). `next_fire` lives only in a dict (`agents/scheduler.py:69-70,103-109`) and is recomputed from "now" at registration, so a fire missed during downtime is skipped |
| Scheduler REST API | Not supported | No scheduler routes except the digest schedule (`server/digest_routes.py:94`). Tasks are created through the LLM tool `schedule_task` (`scheduler/tools.py:14-110`) or the CLI |
| Misfire handling | Partially implemented | TaskScheduler: overdue task fires once, then `next_run` is recomputed from now (verified). No policy options (skip, catch-up-all, grace window) |
| Time zones | Partially implemented | Cron evaluated in an IANA zone if `metadata.timezone` is set (`scheduler/scheduler.py:303-333`). The `schedule_task` tool does not pass a timezone (`scheduler/tools.py:86-92`), so LLM-created cron jobs are UTC. `once` values are compared as strings (see 1.9 defect) |
| Idempotency / dedup of sends | Not supported | No idempotency key on runs; `task_run_logs` is an append log (`scheduler/store.py:26-35`). State is updated after execution (`scheduler/scheduler.py:262-270`), so a crash mid-run causes a re-run |
| REST API server | Implemented but not tested | Route inventory in 1.6 |
| OpenAI-compatible endpoints | Implemented but not tested | `POST /v1/chat/completions` (`server/routes.py:159`), `GET /v1/models`; streaming variant and WebSocket `/v1/chat/stream` (`server/api_routes.py:713`) |
| Model provider abstraction, local LLM | Implemented but not tested | `engine/` — `ollama.py`, `_openai_compat.py`, `openai_compat_engines.py`, `cloud.py`, `litellm.py`, `nim.py`, `gemma_cpp.py`, `apple_fm.py`, `multi.py`; extras `inference-cloud`, `inference-google`, `inference-litellm`, `inference-mlx` |
| Docker deployment | Documented but not verified | Files read, not built (no Docker daemon). **`docker-compose.yml` declares a volume for Ollama models only; the `jarvis` service has no volume for `/home/openjarvis`**, so all SQLite state is lost when the container is recreated unless the operator adds one |
| Authentication | Requires configuration | Single shared bearer key (`server/auth_middleware.py:30-63`), constant-time compare, refuses non-loopback bind without a key (`server/auth_middleware.py:104-124`). No users, roles or per-client tokens. If no key is set, the check is skipped (`auth_middleware.py:50`) |
| External invocation of agents | Implemented but not tested | `POST /v1/chat/completions`; `POST /v1/managed-agents/{id}/run` and `/message` (`server/agent_manager_routes.py:1651`); Python SDK `Jarvis.ask()` (`sdk.py:124-271`) |
| External invocation of a single tool over REST | Not supported | `/v1/tools` exposes list and credential management only (`agent_manager_routes.py:2380`); no execute route found |
| Human approval | Partially implemented | `ToolSpec.requires_confirmation` blocks execution when no interactive callback exists (`tools/_stubs.py:401-418`). A separate SQLite approval queue with tiers and remembered decisions (`tools/approval_store.py:27-44,160-185`) plus `GET /v1/approvals/pending`, `POST /v1/approvals/{id}/approve|deny` (`server/approval_routes.py:49-69`). The queue is wired to the proactive agent's fixed action types only: `sms_draft_reply`, `email_delete`, `email_archive`, `sms_send`, `calendar_decline` (`tools/proactive_tools.py:461-513`) |
| Prompt-injection defences | Implemented but not tested | Regex scanner (`security/injection_scanner.py:26`), taint labels (`security/taint.py`), memory facts flagged by the scanner are stored as untrusted and withheld from prompts (`memory/store.py:138-146`), SSRF blocklist (`security/ssrf.py`). Regex scanning is a heuristic; effectiveness unknown |
| Tool permissions (capabilities) | Partially implemented | RBAC capability policy exists but is "open by default" unless `default_deny=True` (`security/capabilities.py:72-87,146,163`) |
| Sandbox | Requires configuration | Docker container runner (`sandbox/runner.py:29`), WASM runner (`sandbox/wasm_runner.py`, extra `sandbox-wasm`), subprocess env isolation (`security/subprocess_sandbox.py`) |
| Tests and CI | Implemented but not tested | 679 `test_*.py` files; CI runs ruff, pytest on Python 3.11 and 3.12 with the Rust extension built, a Windows job, security audit gate (`.github/workflows/ci.yml:25-195`), plus `security-sast.yml`, `docker-validation.yml`. Suite not run here |
| Analytics | Requires configuration | PostHog is a core dependency (`pyproject.toml`), but `AnalyticsConfig.enabled` defaults to `False` (`core/config.py:1211-1224`) |

## 1.4 Data model notes

All persistent schemas found:

| Store | Tables | Nature |
|---|---|---|
| `scheduler.db` | `scheduled_tasks(id, prompt, schedule_type, schedule_value, context_mode, status, next_run, last_run, agent, tools, metadata)`, `task_run_logs(task_id, started_at, finished_at, success, result, error)` | A scheduled *prompt*, not a reminder with a completion condition. No `until`, no `snooze_until`, no link to a domain object. `scheduler/store.py:10-36` |
| Agent manager | `managed_agents`, `agent_tasks(description, status, progress_json, findings_json)`, `channel_bindings`, `agent_checkpoints`, `agent_messages`, `agent_learning_log` | `agent_tasks` are work items for an agent, not user tasks: no due date, assignee, recurrence or priority. `agents/manager.py:24-91` |
| Memory documents | `documents(id, content, source, metadata, created_at)` + `documents_fts` | Text blobs. `tools/storage/sqlite.py:61-75` |
| Knowledge store | `knowledge_chunks(doc_id, content, source, source_id, doc_type, title, author, participants, timestamp, thread_id, channel, url, metadata, chunk_index, embedding, content_hash, deleted_at, ...)` + `knowledge_fts` | The best-designed store: provenance fields make "retrieval with sources" possible. Still chunked text. `connectors/store.py:28-67` |
| Knowledge graph | `entities(entity_id, entity_type, name, properties)`, `relations(source_id, target_id, relation_type, weight, properties)` | Generic; could represent people, not designed for it. `tools/storage/knowledge_graph.py:66-90` |
| Facts | JSONL lines `{text, source, created_at, trust}` | Capped at 1000, oldest evicted. `memory/store.py:128-146,339-346` |
| Agent memory file | `MEMORY.md` edited by the `memory_manage` tool | A Markdown file. `tools/memory_manage.py:15-26` |
| Approvals | `pending_actions(action_type, description, payload, permission_key, tier, status, created_at, expires_at, notification_sent, decision_at)`, `permission_memory` | A useful pattern for scenario E. `tools/approval_store.py:160-185` |

Answer to the workstream question: OpenJarvis memory is **agent context plus RAG**, not a long-term
personal-information database with structured records. Three facts support this: the fact store
evicts beyond 1000 entries, the document stores hold untyped text, and facts are created by LLM
extraction rather than by a deterministic write path.

Nothing in any schema represents money, currency, a ledger entry, a counterparty balance, or an
obligation state.

## 1.5 Scheduling in detail

Two schedulers exist and they do not share state.

**TaskScheduler** (`src/openjarvis/scheduler/scheduler.py`)

- One daemon thread polls SQLite every `poll_interval` seconds, default 60 (`:191-203`).
- Due query: `status='active' AND next_run <= now` using **string comparison of ISO timestamps**
  (`scheduler/store.py:104-111`).
- Each due task is executed synchronously in the polling thread by calling `system.ask(prompt, agent=..., tools=...)`
  (`:238-241`). A slow LLM call delays every other due task.
- After execution it writes a run log, sets `last_run`, recomputes `next_run`; a `once` task whose
  `last_run` is set gets `next_run=None` and `status='completed'` regardless of success (`:262-270`, `:291-296`).
- Exceptions are caught and logged; there is no retry and no backoff (`:245-247`).
- Operations: create, list, pause, resume, cancel (`:129-187`). Resume recomputes `next_run` from now.
  There is no "pause until date" and no end condition.

**AgentScheduler** (`src/openjarvis/agents/scheduler.py`)

- 1-second tick over an in-memory dict of `next_fire` values (`:69-70`, `:183-226`).
- Agent config (cron or interval, timezone) is persisted in `managed_agents.config_json`, but the
  next fire time is not. On restart it is recomputed from now (`:95-109`).
- Skips agents in `paused`, `archived`, `running`, `budget_exceeded`, `stalled` (`:198-205`);
  stall detection with up to 5 retries (`:228-283`).

## 1.6 API surface (external application view)

Route prefixes found in `src/openjarvis/server/`:

- OpenAI-compatible: `POST /v1/chat/completions`, `GET /v1/models`, `POST /v1/models/pull`, `DELETE /v1/models/{name}`
- Agents: `/v1/agents`, `/v1/managed-agents` (CRUD, `run`, `pause`, `resume`, `recover`, `message`, `tasks`, `channels`, `traces`, `state`), `WS /v1/agents/events`
- Memory: `POST /v1/memory/store`, `POST /v1/memory/search`, `POST /v1/memory/index`, `GET /v1/memory/stats|config`
- Channels: `GET /v1/channels`, `GET /v1/channels/status`, `POST /v1/channels/send`
- Approvals: `GET /v1/approvals/pending`, `POST /v1/approvals/{id}/approve|deny`
- Connectors: `/v1/connectors/{id}/connect|disconnect|sync|oauth/start|oauth/callback`, `/v1/connectors/upload/ingest`
- Skills, sessions, traces, telemetry, budget, learning, optimize, feedback, speech (`/v1/speech/transcribe|synthesize`), `/metrics`, `/health`
- Webhooks: `/webhooks/twilio`, `/webhooks/whatsapp`, `/webhooks/bluebubbles`, `/webhooks/sendblue`

Gaps for our use: no REST for scheduled tasks, no direct tool execution endpoint, no multi-user
auth, and `/v1/memory/store` accepts only `content` + `metadata` (`server/api_routes.py:236-246`).

## 1.7 License and reuse analysis

- License: Apache-2.0. `LICENSE` is the standard text with "Copyright 2025 The OpenJarvis Authors"
  (`LICENSE:178`); `pyproject.toml:15` `license = {text = "Apache-2.0"}`.
- No other `LICENSE`, `NOTICE` or `COPYING` file exists anywhere in the tree (searched), so no
  differently-licensed subdirectory was found. No `NOTICE` file exists upstream.
- Third-party: the Baileys bridge lockfile lists MIT, Apache-2.0, BSD-3-Clause and BlueOak-1.0.0
  packages. Licences of bundled skill data under `src/openjarvis/skills/data` and eval datasets
  were not audited — **unknown**.
- Non-licence risk: Baileys uses the unofficial WhatsApp Web protocol, which is a terms-of-service
  and account-ban risk independent of software licensing.

| Reuse mode | Assessment |
|---|---|
| Fork as product base | Not recommended. 321 commits in the last three months, 1476 in nine months, version tags of the form `v1.0.5.dev1474`: a fork would diverge within weeks. The domain we need is absent, so the fork would carry about 180k lines of unrelated Python |
| Use as external service (optional AI layer) | Reasonable. Our backend would call `POST /v1/chat/completions` or a managed agent, and expose our own API to it as MCP tools (the MCP client supports stdio and streamable HTTP). Core logic stays outside |
| Reuse code | Selectively, under Apache-2.0 with attribution: channel adapters (`channels/telegram.py`, `channels/whatsapp.py`, webhook signature checks in `server/webhook_routes.py`), `tools/approval_store.py`, `security/ssrf.py`. Each is small and separable |
| Reuse ideas | Typed registries (`core/registry.py`), tiered approvals with remembered decisions, trust tiers on stored facts, bind-safety check, hardened systemd unit |

## 1.8 Maturity observations

- Tests: 679 test files mirroring the package layout; markers separate live, cloud, GPU and Docker tests (`pyproject.toml:294-309`).
- CI: lint, typed test matrix, Windows job, SAST, Docker validation, installer integration, PyPI publish (`.github/workflows/`).
- Code quality: consistent typing and docstrings; many comments reference issue numbers, indicating fixes driven by real bug reports (for example `memory/store.py:296`, `server/auth_middleware.py:45`).
- Churn: very high. Self-declared alpha. Automated commits (`github-actions[bot]` 256, dependabot 47) inflate the count, but human commit rate is still high.
- Build weight: the Rust extension is required for the default memory backend, so every deployment needs a maturin build or a prebuilt wheel.
- Inline defects observed: `system/builder.py:591-593` assigns `db_path` from `config.hardware.platform` with the comment "unused, just for fallback"; the `once` timestamp comparison defect in 1.9.

## 1.9 Local verification run (TaskScheduler only)

Script: `/tmp/claude-0/s/360780241937/scratchpad/work-jarvis/sched_test.py`. It loads
`scheduler/store.py` and `scheduler/scheduler.py` directly (bypassing the package `__init__`),
with `croniter` installed in a venv and a stub `system.ask`.

| Check | Result |
|---|---|
| Cron `0 9 * * *` with `metadata.timezone=America/Lima` | `next_run` stored as `14:00:00+00:00` (correct, UTC-5) |
| Close store, reopen ("restart") | 3 tasks still present |
| Cron task backdated 3 days, then scheduler started | Executed **once**, `next_run` moved to the next 09:00 Lima. No duplicate, no catch-up of the 3 missed days |
| `once` task whose time passed during downtime | Executed once after restart, then `completed` |
| `once` task while `system.ask` raises ("LLM provider down") | Run logged with `success=0`, task set to **`completed`, `next_run=None`**. The reminder is lost; no retry |
| `once` task 2 hours in the future written with offset `-05:00` | Reported **due now** (string `2026-12-22T03:27…-05:00` sorts before `2026-12-22T06:27…+00:00`) |
| `once` task 10 minutes in the past written with offset `+05:30` | Reported **not due** |

The last two rows are a correctness defect: `once` schedule values are stored verbatim
(`scheduler/scheduler.py:291-296`) and compared lexically (`scheduler/store.py:104-111`), and
neither the tool (`scheduler/tools.py:86-92`) nor the scheduler normalises them to UTC. A user in
Lima (UTC-5) who supplies a local-offset timestamp gets an early fire.

Not run: the server, any agent, any channel, Docker, the test suite.

## 1.10 Scenario assessment

| Scenario | Out of the box | Needs custom code |
|---|---|---|
| A — "remind me every day until I mark the bill paid" | A daily cron task can be created and will run an LLM prompt each day; it can be cancelled by id via tool or CLI | The "until paid" condition, a bill entity, a mark-paid action, a deterministic notification (currently the message is whatever the model returns), a REST endpoint. Effectively the whole feature |
| C — loan of S/500, partial repayments, balance from transactions, follow-up until settled | Nothing. A model could write free text into `MEMORY.md` or the fact store | Ledger, transactions, balance computation, settlement detection, follow-up policy. All of it. Letting an LLM hold balances in text memory would be unsafe |
| E — scheduled WhatsApp sends to a provider until an invoice arrives, with approval and dedup | Pieces exist: WhatsApp Cloud API text send, inbound webhook with HMAC, approval queue with REST | Cloud API template messages (required by Meta outside the 24-hour window; only `type: text` is implemented), an invoice-arrived condition, wiring WhatsApp sends into the approval queue (not among its five action types), idempotency keys, send-failure handling (errors are swallowed) |
| F/G — permanent memory "my Honda HR-V needs maintenance at 45,000 km", retrieval months later with sources | `POST /v1/memory/store` then `/v1/memory/search` should return the text with `source` and `metadata` if the Rust backend is installed. Not executed here | Guarantee of permanence (the fact store evicts past 1000; the document store does not, but has no backup or versioning), structured fields (vehicle, odometer threshold), an odometer-based trigger. Docker default loses data on container recreation |
| I — server restart without lost or duplicated schedules | TaskScheduler: verified persistent, one catch-up fire, no duplicates on clean restart | TaskScheduler is off by default and not started by `jarvis serve`; crash during a run causes a re-run (at-least-once, no dedup); AgentScheduler skips fires missed during downtime |
| J — LLM provider outage | Nothing continues. Every scheduled run is an LLM call | A notification path independent of the model. Verified: a one-shot task during an outage is marked completed and never retried |
| K — snooze until Friday, then resume daily | `pause` and `resume` exist as manual operations | `snooze_until` with automatic resume |

## 1.11 Scores (0–5)

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 2 | Real FTS5 + embedding chunk store with provenance fields, but it is RAG over text; fact store capped at 1000; retrieval quality not run |
| Task & obligation management | 1 | Only agent work items and scheduled prompts; no user task or obligation model |
| Conditional follow-up engine | 1 | Cron/interval/once only; no until-condition, snooze, escalation or retry; verified loss of one-shot on failure |
| Financial obligations & partial payments | 0 | No ledger, amount, currency or balance anywhere in the schemas |
| People & relationships | 1 | Contacts ingested as text chunks; generic entity/relation graph; no relationship history model |
| API & extensibility | 3 | Broad FastAPI surface, OpenAI-compatible endpoint, typed registries, MCP client; no scheduler REST, no tool-exec endpoint, single shared key |
| Linux/Docker deployment | 3 | Pinned multi-stage Dockerfile, compose, hardened systemd unit; compose lacks a data volume; Rust build mandatory; not built here |
| Reliability & data integrity | 2 | Persistence verified; timestamp comparison defect verified; no retries, no idempotency, per-subsystem SQLite files without migrations |
| Resource efficiency | 2 | Core dependencies include `datasets`, `pyarrow`, `posthog`, `openai`, `nvidia-ml-py`; needs an inference engine (Ollama container in compose); GPU optional |
| License & reuse compatibility | 5 | Apache-2.0 throughout, no differently-licensed subtree found |

## 1.12 Open questions (OpenJarvis)

1. Does `POST /v1/memory/search` return stable source identifiers end to end? Needs a run with the Rust wheel built.
2. Retrieval quality in Spanish (FTS tokenizer is `porter unicode61`, an English stemmer — `tools/storage/sqlite.py:73`). Needs testing with Spanish text.
3. Idle RAM and CPU of `jarvis serve` without a local model. Needs a container run.
4. Can the Rust MCP crate serve MCP externally? No listener found; not confirmed absent.
5. Licences of bundled skill data and eval datasets.
6. Behaviour of the Telegram channel on restart given `drop_pending_updates=True`: are user replies sent during downtime lost? Code suggests yes.
7. Whether `SystemBuilder` ever calls `TaskScheduler.start()`; grep found `start()` only in `cli/scheduler_cmd.py:313`.

---

# Part 2 — OpenUltron

## 2.1 Summary verdict

**Facts**

- OpenUltron is a rename-fork of OpenJarvis created as a single squashed commit on 2026-11-28
  (`8835cb0`), with the Python package renamed `openjarvis` → `ultron` and the Rust crates
  `openjarvis-*` → `ultron-*`. `NOTICE` states it "is a derivative work based on OpenJarvis".
- No upstream merge or sync commit appears in its 121-commit history.
- What it adds is a Windows desktop voice assistant: tray app, wake word, owner voice
  identification, Windows UI Automation mouse/keyboard control, a dedicated Edge browser driven by
  Playwright, webcam vision, an Android companion, and a "brain" that talks to a cloud router.
- Its independent memory and reminder features are four small SQLite tables
  (`src/ultron/server/ultron_safety.py:117-122`).

**Assessment**

Nothing in OpenUltron is a better foundation than OpenJarvis for our purposes, and its additions
are tied to an interactive Windows desktop. The only independently interesting ideas are small:
a reminder loop that does not need an LLM to deliver, and a "prepare, then confirm on the user's
next message" pattern for risky actions. Both are simpler to rewrite than to extract.

## 2.2 Inherited versus independent

Method: both trees were walked, paths and contents lower-cased, and the tokens
`openjarvis` / `open ultron` / `ultron` / `jarvis` collapsed to one placeholder before comparison
(script `/tmp/claude-0/s/360780241937/scratchpad/work-jarvis/cmp.py`). The comparison is against
OpenJarvis HEAD of 2026-12-22, not the fork point, so upstream changes made after 2026-11-28 also
appear as "modified".

| Category | Files | Notes |
|---|---|---|
| Identical to OpenJarvis after rename | 1872 | |
| Present in both, content differs | 311 | Mostly small. Largest source diffs: `channels/telegram.py` (+146), `engine/openai_compat_engines.py` (+146), `server/api_routes.py` (+54/−19), `tools/shell_exec.py`, plus icons and README |
| Only in OpenUltron | 157 | 53 under `android/`, about 25 in `src/ultron/`, about 30 front-end files, about 25 tests, images |
| Only in OpenJarvis | 33 | Leaderboard docs, some desktop UI components, newer upstream tests |

Python line counts: OpenJarvis `src` 181,512 lines in 692 files; OpenUltron `src` 191,826 lines in 712 files.

**Inherited, therefore not counted as a second implementation:** agent framework, tool registry
and executor, skills, MCP client/server, all channels including both WhatsApp implementations,
connectors, both schedulers, memory backends and fact store, FastAPI server and OpenAI-compatible
endpoint, auth middleware, security scanners, sandbox, engines, Docker and systemd files
(`deploy/docker/Dockerfile` differs from upstream only by renamed identifiers), CI workflows
(same 14 workflow files), Rust crates.

**Independently implemented (new files):**

| File | Lines | Purpose (from module docstring and code) |
|---|---|---|
| `src/ultron/server/ultron_brain.py` | 2663 | Chat loop against "OmniRoute" (OpenAI-compatible router at `http://127.0.0.1:20128`, `:38-43`), Gmail read/draft tools, confirm-on-next-message |
| `src/ultron/ultron_desktop.py` | 1401 | Windows tray app, microphone loop, wake word, STT |
| `src/ultron/server/desktop_control.py` | 1080 | Mouse and keyboard through Windows UI Automation |
| `src/ultron/server/assistant_tools.py` | 927 | remember / recall / forget, reminders, calendar (ICS), morning brief, screen reading, clipboard, file search |
| `src/ultron/server/self_dev.py` | 661 | Experimental self-modification through headless Claude Code in a git worktree |
| `src/ultron/server/bugbounty.py` | 580 | Scoped recon tooling |
| `src/ultron/server/browser_control.py` | 532 | Separate Edge profile driven by Playwright |
| `src/ultron/server/pilot_mode.py` | 522 | Streaming command language that drives the PC |
| `src/ultron/server/pc_control.py` | 521 | Open/close apps, system status (Windows, with a macOS flag at `:28`) |
| `src/ultron/server/ultron_safety.py` | 173 | Redaction, action log, the `ultron.db` schema |
| `src/ultron/voice_id.py` | 172 | Speaker verification (WeSpeaker ResNet34, ONNX) |
| `src/ultron/server/vision_mode.py` | 172 | One webcam frame per question to a vision model |
| `src/ultron/server/app_tracker.py` | 172 | Foreground-app usage tracker; exits unless `win32` (`:141`) |
| `src/ultron/ultron_voice.py` | 137 | Edge neural TTS plus DSP effect |
| `src/ultron/phone_link.py`, `owner_lock.py`, `pilot_cursor.py`, `pilot_pill.py`, `cursor_render.py`, `server/sentinel_mode.py`, `agents/ultron.py` | 36–226 each | Phone pairing key, owner key, on-screen overlays, look selection, thin agent wrapper |
| `android/` | 53 files | Tauri Android shell |
| `frontend/src/pages/UltronPage.tsx` and `frontend/src/lib/*` | about 30 files | Orb UI, hands-free, echo filter, QR pairing, `license.ts` (Pro key check) |

## 2.3 Architecture of the additions

```mermaid
flowchart TB
  subgraph Desktop["Windows desktop session"]
    TRAY[ultron_desktop.py: tray + mic loop]
    WW[Wake word / tiny Whisper + faster-whisper STT]
    VID[voice_id.py: owner voiceprint]
    HUD[UltronPage.tsx orb / hologram in Tauri WebView]
    UIA[desktop_control.py: UI Automation mouse + keys]
    EDGE[browser_control.py: Playwright -> separate Edge profile]
  end
  subgraph Server["Inherited FastAPI server + /v1/ultron/* routes (localhost)"]
    BRAIN[ultron_brain.py: tool loop, pending-confirm state]
    AT[assistant_tools.py: memory, reminders, ICS calendar, brief]
    SAFE[ultron_safety.py: redact, action log]
    LOOP[_scheduler thread: every 15 s]
  end
  DB[(ultron.db: actions, memory, reminders, kv)]
  OMNI[OmniRoute or other OpenAI-compatible provider]
  LOCAL[Local fallback model via Ollama]
  TG[Telegram Bot API sendMessage]
  PHONE[Android app via Tailscale + pairing key]
  INH[Inherited OpenJarvis stack: agents, channels, schedulers, memory]

  TRAY --> WW --> VID --> BRAIN
  HUD --> BRAIN
  PHONE --> BRAIN
  BRAIN --> OMNI
  BRAIN -.fallback.-> LOCAL
  BRAIN --> AT --> DB
  BRAIN --> UIA
  BRAIN --> EDGE
  SAFE --> DB
  LOOP --> DB
  LOOP --> TG
  LOOP --> HUD
  Server --- INH
```

## 2.4 Capability table (additions only)

| Capability | Classification | Evidence and notes |
|---|---|---|
| Voice assistant loop (mic → STT → brain → TTS) | Implemented but not tested | `src/ultron/ultron_desktop.py:1-12,600-658`; TTS `src/ultron/ultron_voice.py:1-6` (`edge-tts`, a Microsoft online voice service); extra `ultron-desktop` in `pyproject.toml:179-184` |
| Wake word | Implemented but not tested | Docstring and dependency name openWakeWord (`ultron_desktop.py:8,51`; `pyproject.toml:182`); the model loader at `ultron_desktop.py:600-610` also builds a `tiny.en` Whisper named `wake`. Which one gates activation was not traced — mechanism partly **unknown** |
| Owner voice identification | Implemented but not tested | `src/ultron/voice_id.py:1-10`; model downloaded at first run, CC BY 4.0 (`NOTICE`) |
| Desktop automation | Implemented but not tested | `src/ultron/server/desktop_control.py:1-12` — Windows UI Automation only; dependency `uiautomation>=2.0.20; sys_platform == 'win32'` (`pyproject.toml:175`) |
| Browser automation | Implemented but not tested | `src/ultron/server/browser_control.py:1-12` — a visible Edge window with its own profile through Playwright; password fields refused; risky clicks prepared then confirmed |
| Memory extension | Implemented but not tested | Table `memory(id, fact UNIQUE, ts)` (`ultron_safety.py:119`); `remember` requires an explicit trigger word in the user's utterance, refuses secrets, and **deletes everything older than the newest 200 rows** (`assistant_tools.py:613-634`, eviction at `:631`); `recall` returns up to 200 facts with no search (`:645-646`) |
| Reminders | Implemented but not tested | Table `reminders(id, due REAL, text, done)` (`ultron_safety.py:120`). One-shot only: `set_reminder` takes `at` or `in_minutes` (`assistant_tools.py:97-98,256-273`, insert at `:661`). A thread polls every 15 s, **marks rows done first, then delivers** to the HUD queue and Telegram (`assistant_tools.py:320-335`). Delivery needs no LLM. No recurrence, no snooze, no until-condition, naive local time, no retry if Telegram fails (`:287-308` logs and continues) |
| Calendar | Requires configuration | Read-only: fetches a secret ICS URL from `GOOGLE_CALENDAR_ICS`, cached 5 minutes (`assistant_tools.py:389-402`). No event creation |
| Email | Requires configuration | Gmail read and draft through IMAP/SMTP app password; sending only after the user's next message is a clear yes (`ultron_brain.py:1-8`) |
| Telegram | Requires configuration | Inherited channel plus voice-note transcription and spoken replies (diff of `channels/telegram.py`, +146 lines); reminder push uses a direct `sendMessage` call (`assistant_tools.py:287-308`) |
| API availability | Implemented but not tested | 27 routes under `/v1/ultron/*` (`reply`, `reply/stream`, `speak`, `events`, `history`, `actions`, `vision`, `pilot`, `voice`, `phone`, `owner`, ...). There is **no REST route for reminders or memory**; they are reachable only as model tools inside `/v1/ultron/reply` |
| Linux support | Partially implemented | The inherited server should run on Linux. Additions are Windows-specific: `Start Ultron.cmd`, `pythonw.exe` launch (`ultron_desktop.py:4`), UI Automation, `app_tracker.py:141` returns unless `win32`, `assistant_tools.py:836` checks `os.name != "nt"` |
| Docker / headless | Documented but not verified | Docker files are the inherited ones. Voice, tray, UI Automation and the visible Edge browser require an interactive desktop session; none of them can work in a headless container |
| Human approval for risky actions | Implemented but not tested | "Prepare, return `{"confirm": ...}`, execute only on a clear yes in the next message" (`pc_control.py:1-10`, `desktop_control.py:8-11`, `browser_control.py:7-9`); tests such as `tests/server/test_pending_expiry.py`, `tests/test_yes_restates.py` |
| Action audit log | Implemented but not tested | Table `actions(ts, channel, tool, args, result)` with redaction and 500-char truncation (`ultron_safety.py:118,125-133`) |
| Phone link | Requires configuration | Pairing key header `X-Ultron-Phone`, reachability through Tailscale (`src/ultron/phone_link.py:1-9`) |
| Self-modification ("self-dev") | Implemented but not tested | `src/ultron/server/self_dev.py:1-12`. A risk surface, not a feature we need |
| Paid "Pro" key | Implemented but not tested | Ed25519-signed key checked offline in the front end (`frontend/src/lib/license.ts:1-25`), used by `frontend/src/pages/UltronPage.tsx:357`. What it gates was not traced — **unknown** |

## 2.5 Data model notes

`ultron.db` (`src/ultron/server/ultron_safety.py:117-122`):

```sql
CREATE TABLE IF NOT EXISTS actions (ts REAL, channel TEXT, tool TEXT, args TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS memory (id INTEGER PRIMARY KEY, fact TEXT UNIQUE, ts REAL);
CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY, due REAL, text TEXT, done INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
```

- No recurrence rule, time zone, owner, link to any entity, or delivery log on `reminders`.
- `memory` is a rolling window of 200 strings.
- A new connection is opened and the schema script re-run on every call to `db()` (`ultron_safety.py:113-123`).
- State still lives under `~/.openjarvis` (`voice_id.py:4`, `phone_link.py:6`, `owner_lock.py:4`).

## 2.6 License and attribution compliance

- `LICENSE` is byte-identical to upstream after name normalisation, retaining "Copyright 2025 The OpenJarvis Authors" (`LICENSE:178`).
- `NOTICE` adds the fork's copyright, names OpenJarvis and its authors, disclaims affiliation, and
  lists two Creative Commons assets: the "Lee Perry-Smith" head scan (CC BY 3.0) and the WeSpeaker
  model (CC BY 4.0, downloaded at first run).
- `pilot_mode.py:10` credits an MIT project for an idea.
- Gap: Apache-2.0 section 4(b) asks that modified files carry notices of change. A search for such
  notices in `src/` found none, and the squashed initial commit removes upstream history. This is a
  common omission and low risk for us, but it means provenance of individual modified files can be
  established only by diffing, as done here.
- The front end embeds a paid-licence key check. The code is still Apache-2.0; the commercial
  intent is a signal about project direction rather than a licence restriction.

| Reuse mode | Assessment |
|---|---|
| Fork | No. It is a fork of a fast-moving upstream with no sync history, plus Windows-only additions |
| External service | No. The additions need a logged-in Windows desktop; the reusable parts are the inherited ones, better taken from upstream |
| Reuse code | Not worthwhile. The reminder loop is about 40 lines and has at-most-once delivery |
| Reuse ideas | Yes, three: (1) reminder delivery that never touches the LLM; (2) "prepare then confirm" two-step for outbound or destructive actions with expiry; (3) refusing to store secrets in memory and requiring an explicit user trigger before writing memory |

## 2.7 Maturity observations

- 121 commits in 24 days; effectively one maintainer; 14 commits authored as "Claude".
- 698 test files, of which about 25 are new; new tests target desktop behaviour with fakes (`tests/desktop_fakes.py`).
- Recent merged pull requests are Windows fixes ("fix/windows-test-sweep", "fix/windows-sandbox-daemon", "fix/whatsapp-npm-windows").
- Feature breadth for the age of the project (bug-bounty tooling, self-modifying code, webcam vision, paid keys) suggests exploration rather than consolidation.
- `SECURITY-ASSESSMENT.md` is a self-assessment; it states analytics, leaderboard and update checks were removed. Not independently verified.

## 2.8 Scenario assessment

| Scenario | Out of the box | Needs custom code |
|---|---|---|
| A — daily reminder until bill marked paid | One-shot reminder only. The inherited cron scheduler has the same limits as upstream | Recurrence, completion condition, everything else |
| C — loan with partial repayments | Nothing | Everything |
| E — scheduled WhatsApp until invoice arrives, approval, dedup | Inherited WhatsApp channels only; the confirm-on-next-message pattern is conversational, not a queue | Everything listed for OpenJarvis |
| F/G — permanent memory with sources months later | `remember` stores a string; evicted after 200 newer facts; `recall` returns the list without sources | Everything; the 200-row window contradicts "permanent" |
| I — restart without lost or duplicated schedules | Reminders persist in SQLite and overdue ones fire after restart; rows are marked done before delivery, so a crash in between loses the reminder (at-most-once) | Delivery log, retry, exactly-once handling |
| J — LLM outage | Reminder delivery to HUD and Telegram continues, since `_scheduler` calls no model for reminders (`assistant_tools.py:324-335`). The morning brief does call the model (`:347-349`) | Nothing for one-shot reminders; they cannot be *created* without the model, as there is no REST route |
| K — snooze until Friday then resume daily | Nothing | Everything |

## 2.9 Scores (0–5)

| Dimension | Score | Justification |
|---|---|---|
| Personal memory & retrieval | 1 | Own addition is a 200-row rolling list without search; inherited stores not counted twice |
| Task & obligation management | 0 | Nothing added |
| Conditional follow-up engine | 1 | One-shot reminders, LLM-free delivery, but at-most-once and no recurrence or conditions |
| Financial obligations & partial payments | 0 | Nothing |
| People & relationships | 0 | Nothing added |
| API & extensibility | 2 | Inherited API plus `/v1/ultron/*`, which is conversational and localhost-oriented; no REST for reminders or memory |
| Linux/Docker deployment | 1 | Additions are Windows desktop; only the inherited server is headless-capable |
| Reliability & data integrity | 1 | Mark-done-before-send, naive local times, silent eviction |
| Resource efficiency | 1 | Everything upstream needs, plus Whisper, ONNX speaker model, Playwright/Edge, a desktop session |
| License & reuse compatibility | 3 | Apache-2.0 with proper NOTICE; CC BY assets, no per-file change notices, no upstream sync, paid-key layer |

## 2.10 Is any component valuable independently of the desktop experience?

No component is worth adopting as code. Independently of the desktop, OpenUltron contributes two
tables and a 15-second polling loop. The ideas in 2.6 are worth carrying into our design notes.
Everything else of value is OpenJarvis, and should be evaluated and consumed from upstream.

## 2.11 Open questions (OpenUltron)

1. Exact fork-point commit in OpenJarvis (upstream HEAD on 2026-11-28 was `9c03f6c`; the squashed import prevents confirmation).
2. What the Pro key gates.
3. Whether wake detection uses openWakeWord, tiny Whisper, or both in sequence.
4. Whether the inherited server starts cleanly on Linux with the Ultron routes mounted (`assistant_tools.start()` is called unconditionally at `src/ultron/server/app.py:492`). Needs a run.
5. Whether the self-assessment's claim that analytics were removed holds across all code paths.

---

# Part 3 — Cross-cutting conclusions for the main report

**Facts**

1. Neither repository contains a model for obligations, money, partial repayments or people.
2. In both, recurring scheduling exists only as "run an LLM prompt on a cron" (one implementation, in OpenJarvis).
3. OpenJarvis's persistent scheduler survives restart without duplicates on clean shutdown (verified), loses one-shot tasks on execution failure (verified), and mis-orders non-UTC one-shot timestamps (verified).
4. OpenJarvis implements both the official WhatsApp Cloud API (text only) and unofficial Baileys.
5. OpenUltron is OpenJarvis plus a Windows desktop layer; 1872 of its files are identical to upstream after renaming.

**Assumptions**

- Classifications marked "Implemented but not tested" assume the code behaves as read.
- The comparison baseline is upstream HEAD, not the fork point.

**Recommendations**

- Do not fork either project as the platform base.
- Treat OpenJarvis as a candidate for the optional AI layer, consumed as an external service and
  given access to our backend through MCP tools; compare it against lighter alternatives in the
  AI-framework workstream before committing, given its dependency weight and churn.
- Drop OpenUltron from further evaluation.
- Design requirements derived from the defects seen here: store all instants in UTC and compare as
  instants; separate "notification due" from "LLM available"; record each delivery attempt with an
  idempotency key; mark delivered only after the send is acknowledged; make follow-up end
  conditions data, not prompts.
