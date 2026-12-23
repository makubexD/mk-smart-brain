# Deliverable 10 — Architecture Decision Records

Each record states its status. Phase 0 results are in `11-phase0-results.md`.

Evidence references point to the notebooks in `research/notebook/`.

---

## ADR-01 — Modular monolith, not microservices

**Status.** Revised and accepted (Phase 0): several users, not one.

**Context.** Many users, one server, one database. The ledger, commitment state and follow-up policy must change together in one transaction.

**Decision.** One deployable backend with internal modules, run as an API process and a ticker process (ADR-13). The modules are identity, people, memory, commitments, ledger, follow-up, notifications, integrations, AI orchestration, search. Modules call each other through defined interfaces and do not reach into each other's tables.

**Alternatives rejected.** Microservices: no component has separate scaling, release or team needs, and a service boundary would turn single transactions into distributed ones. Composition of existing apps (Architecture B): three sources of truth.

**Consequences.** One image and one database; the ticker may run as its own container. Every module works on one user's records (ADR-13). A module can be extracted later if a real reason appears; none is foreseen.

---

## ADR-02 — PostgreSQL as the only data store

**Status.** Accepted (Phase 0).

**Context.** Financial records need transactions and exact decimals. Search, flexible fields and job claiming are also needed.

**Decision.** PostgreSQL for everything: relational tables, `NUMERIC` money, JSONB for flexible fields, built-in full-text search, `FOR UPDATE SKIP LOCKED` for the ticker and outbox.

**Alternatives rejected.** SQLite: simpler, but weaker for concurrent workers and without the same full-text and locking features. A document store: no cross-record constraints. A graph database: relationships here are one or two hops. A separate vector database: pgvector covers it if needed. Redis: not required when the queue is in PostgreSQL.

**Consequences.** One backup target (`pg_dump` plus the attachment volume). tududi's move from SQLite to PostgreSQL-only in 2026 (notebook 04) is a data point in the same direction.

---

## ADR-03 — AI layer: thin, optional, and without authority

**Status.** Proposed. The layers are not measured until Phase 7.

**Context.** The brief suggests OpenJarvis. The investigation found it alpha, dependent on a Rust extension, guarded by one shared key, with capped memory and schedulers that require an LLM (notebook 01). Nod and Khoj have the same LLM-in-the-loop scheduling (notebooks 02, 06). Letta is retired (notebook 06).

**Decision.**
1. The backend exposes its operations as an MCP server and a REST API. Any agent can attach.
2. The default AI layer is a small module of our own: deterministic parsing first (dates, amounts, known people), then tool calling against an OpenAI-compatible endpoint, local or hosted, in a short loop when a lookup is needed (see below).
3. The model proposes; the backend validates, asks for approval where policy requires, and executes.
4. No agent framework's memory or scheduler is used for our records.

**Alternatives rejected.** OpenJarvis as the foundation: see context. OpenJarvis as the default agent: heavy for the task; kept as an optional attachment. Nod: cannot be driven through an API.

**From Phase 0.** A repayment names a person and the ledger needs a commitment, so one tool-calling request is not enough: either parsing resolves the person first, or the repayment tool accepts a contact name, or the module runs a short tool loop. The model gets no tool that sends a message or grants an approval; approval comes from the user's own session, bound to the exact payload, single-use and expiring.

**To validate in Phase 7.** Run the same five tool-calling tasks through our thin module, OpenJarvis as an MCP client, and one other lightweight MCP-capable agent; compare accuracy, memory use and setup effort.

**Consequences.** Scenario J holds by construction. Changing the AI layer later does not touch stored data.

---

## ADR-04 — Memory is typed relational records, with search as a derived index

**Status.** Accepted (Phase 0). Every record also carries `user_id` (ADR-13).

**Context.** Agent memory systems examined are capped, evicting, or LLM-written free text without provenance (notebooks 01, 02, 06). Note apps have good capture and no link to commitments.

**Decision.** A `memory` table with kind, structured fields, source reference and full revision history. Full-text search through a generated column. Optional embeddings in pgvector as a rebuildable index. Retrieval returns record IDs so that answers can cite stored facts.

**Alternatives rejected.** Letta, mem0 or similar as the store: suited to conversation continuity, not to authoritative records. A note app as the memory backend (Memos, SiYuan): a second system to sync, without revision history (Memos) or with single-user and paid-sync limits (SiYuan).

**Consequences.** A memory never creates a reminder. Converting a memory into a commitment is an explicit action that links the two.

---

## ADR-05 — No external task backend; one commitment model

**Status.** Accepted (Phase 0).

**Context.** Vikunja was run: it is a capable task service, but it has no custom fields, overwrites completion history on repeating tasks, fires reminders once, and lost reminders during a short outage. Its v1 update call wipes unspecified fields (notebook 03). tududi was run: a good backend, with a hard-coded re-notification cadence and a deferral limit (notebook 04). Neither can represent a counterparty, an amount or a completion condition.

**Decision.** Tasks are one `kind` of commitment in our own schema. No external task application is part of the core.

**Alternatives rejected.** Vikunja or tududi as the task source of truth: two owners of "is this done", and a join across systems for every overview. Forking tududi (Architecture A): the reused parts are the easy ones.

**Consequences.** We build list and detail screens ourselves. A one-way projection into Vikunja (API v2 only) or tududi remains possible for anyone who wants that interface.

---

## ADR-06 — Obligations use an append-only ledger with a computed balance

**Status.** Revised and accepted (Phase 0): isolation level and retries.

**Context.** Every existing money-owed model found is a flat row with a mutable amount or a boolean: PMS, Monica 4.x, Monica 5.x. Kindred has a payment table that nothing writes to, and uses floats (notebooks 05, 08).

**Decision.** `ledger_entry` rows that are never updated or deleted. Outstanding balance is a view. Corrections are reversals. Settlement is a deterministic rule evaluated in the same transaction as the entry. One currency per commitment; amounts are `NUMERIC(18,4)`.

**Alternatives rejected.** A stored `remaining` column: drifts from the truth. Double-entry accounting or an external ledger (Firefly III, Formance, TigerBeetle): solves multi-account bookkeeping that is not required (notebook 09).

**Consequences.** A partially repaid loan cannot appear as complete. Each write carries an idempotency key.

**From Phase 0.** The commitment row is locked and the balance validated in a trigger, which is only safe under `read committed`; the trigger rejects any other isolation level. A retried entry that no longer fits the balance fails as overpayment before the unique key is checked. The API looks the key up after taking the commitment lock, or again on that error in a new transaction or after a savepoint; a lookup before inserting alone loses the race between two concurrent retries.

---

## ADR-07 — Scheduler: policy state in rows, a ticker, and an outbox

**Status.** Revised and accepted (Phase 0): no queue library at first.

**Context.** Reusable schedulers examined either need an LLM to act (Nod, OpenJarvis, Khoj), keep state in memory (Vikunja), skip missed runs by default (n8n), or cap reminders per occurrence (Donetick). Queue libraries handle delivery well, but their periodic-job catch-up is weak (notebook 09).

**Decision.** `follow_up_policy.next_fire_at` is the schedule. A ticker claims due policies with `SKIP LOCKED`, inserts an attempt under a unique `(policy_id, scheduled_for)` key, writes outbox rows and advances `next_fire_at`, all in one transaction. A delivery worker sends outbox rows with retry. Missed occurrences are coalesced into one firing and recorded; counting the skipped ones is built in Phase 5.

**Alternatives rejected.** n8n as the scheduler: business rules would live outside the backend, and per-item state would still have to be ours (notebook 02). Temporal: disproportionate at this size. Cron or an in-memory scheduler: fails the restart scenario.

**Consequences.** No queue library is required at first, confirmed by spike 2 (`SKIP LOCKED` and unique keys survived 20 forced kills). If background job variety grows, Procrastinate (Python, MIT) or River (Go) can take over delivery without changing the policy model.

---

## ADR-08 — Notifications through an outbox and channel adapters

**Status.** Accepted (Phase 0): spike 2 showed the at-least-once duplicate.

**Context.** Donetick's persisted notification rows delivered a missed reminder once after restart, though it marks failed sends as sent. Memos drops webhooks when its in-memory queue is full (notebooks 03, 06).

**Decision.** Every outgoing message is first a `notification` row. Adapters implement one interface: send, report status, and validate inbound webhooks. Delivery is at-least-once, with the provider's message ID stored. A failure on one channel is reported to the user on another. A crash between send and record repeats that one send.

**Alternatives rejected.** Sending directly from the ticker: a crash between send and record loses or duplicates messages with no trace. A notification gateway such as Apprise: convenient for breadth, but delivery status and inbound replies are needed per channel.

**Consequences.** "Why was this sent" and "was it delivered" are answerable from rows.

---

## ADR-09 — Search: PostgreSQL text search plus a small local model

**Status.** Revised and accepted by the owner on 2026-12-22 (was: full-text first, vectors optional).

**Context.** Memos and tududi search by substring. Khoj's semantic search requires a mandatory machine-learning stack (notebooks 04, 06). On invented held-out queries, text search found 1 of 10; combined with a small local model it found 7 (notebook 12).

**Decision.** Full-text search with Spanish and simple configurations, trigram matching for names, structured filters and user-editable "also called" words, combined by rank with `paraphrase-multilingual-MiniLM-L12-v2` in int8 on ONNX (CPU, no memory arena, one text at a time). A score cut-off lets it answer "not found". The model is unloaded after a few idle minutes.

**Alternatives rejected.** Meilisearch or Elasticsearch: another service for a small data volume per user. `multilingual-e5-small`: found less and, uncompressed, used 826 MiB. Text search only: missed most related-word queries.

**Consequences.** About 486 MiB while loaded; about 1.5 s more on the first search after unloading (measured as a process start, not yet as a service). Words still answer when the model is unavailable. The cut-off was set on 15 notes and must be set again as data grows.

---

## ADR-10 — API-first; PWA and bots are clients

**Status.** Revised and accepted (Phase 0): user accounts, not only API keys.

**Context.** Several candidates have web interfaces without a usable API (AFFiNE, Nod, PMS without a published description), or documented APIs that cover a fraction of their routes (tududi, Donetick).

**Decision.** A versioned REST API with a complete OpenAPI description, generated from the code and checked in CI. User accounts, with API keys scoped to one user and rotated. Idempotency keys on writes. Merge-patch updates, never full-replace. The PWA and the Telegram and WhatsApp adapters use only this API.

**Alternatives rejected.** Server-rendered pages: ties the backend to one interface. GraphQL: no need for it with a small number of first-party clients.

**Consequences.** Native mobile apps can be added later without backend changes.

---

## ADR-11 — Integrations: Telegram first, official WhatsApp second, n8n optional

**Status.** Revised and accepted (Phase 0): both channels, terms confirmed.

**Context.** Telegram is free and needs no inbound port. The WhatsApp Cloud API needs a business account, templates outside a 24-hour window, recipient opt-in and per-message fees; general-purpose AI assistants are barred on the Business Platform except where law requires it (notebook 10). OpenJarvis and Nod both ship unofficial Baileys paths (notebooks 01, 02).

**Decision.**
1. Telegram with long polling is the first channel.
2. WhatsApp second, only through the Cloud API, with AI an incidental feature there (ADR-03). Whether to build on it before asking Meta about lending is an open owner decision (`HANDOFF.md`).
3. Messages to contacts follow ADR-14.
4. n8n is an optional adapter over signed webhooks and the REST API. It holds no business rules.

**Alternatives rejected.** Unofficial WhatsApp libraries: breach of terms and ban risk. n8n for all integrations: a required extra service for something two adapters cover.

**Consequences.** Scenario E is delivered in its permitted form, which may be narrower than the brief's wording.

---

## ADR-12 — Licence strategy: no copied code; copyleft projects only as separate services

**Status.** Revised and accepted (Phase 0): the application is public.

**Context.** Vikunja, Donetick, Monica, SiYuan, Logseq and Khoj are AGPL. n8n is under the Sustainable Use License with separately licensed enterprise parts. Kindred is under Elastic License 2.0. AFFiNE's server and AppFlowy's official server builds are not open source (notebooks 02, 03, 05, 06, 07).

**Decision.**
1. No source code is copied from any examined project. Ideas and patterns are reimplemented.
2. If a copyleft application is ever used, it runs unmodified as a separate service and is reached over its network API.
3. Dependencies are limited to permissive licences (MIT, BSD, Apache-2.0) or weak copyleft used as an unmodified library (MPL-2.0).
4. The licence of our own code is left open until the intended distribution is decided.

**Risk summary, not legal advice.**

| Mode of use | Risk as understood | Note |
|---|---|---|
| Reimplementing ideas | Low | Ideas are not protected by copyright licences |
| Calling an AGPL app over its API as a separate, unmodified service | Not assessed for a public service | The common reading is that separate programs communicating over a network are not one work. This should be confirmed with counsel before any distribution |
| Forking or embedding AGPL code | High for a closed product | The whole derived work falls under AGPL, including the network-use clause |
| Personal self-hosting of n8n | Low | Permitted by its licence |
| Offering n8n to others as part of a product | High | Restricted by its licence |
| Using Kindred, AFFiNE server or AppFlowy official builds | High | Source-available or closed terms |

**Consequences.** The project keeps full freedom over its own licence.

---

## ADR-13 — Per-user isolation in the database

**Status.** Accepted (Phase 0).

**Context.** The application is public and multi-user (owner, 2026-12-22). A missed filter in one query must not show another user's debts.

**Decision.**
1. Every table carries `user_id`. References between a user's records use composite keys that include it.
2. Row-level security is enabled and forced, on `app.user_id` set per transaction. No value means no rows.
3. Separate login roles: an owner for the schema, `app` with no bypass, and `ticker` with `BYPASSRLS` to read due work across users, with writes on follow-up tables only. None is a superuser. `ticker` runs as its own process with its own credential.
4. Views use `security_invoker`. Trigger functions are owned by `owner` with a fixed `search_path`.
5. Finding the user for a login, API key or chat identity uses a narrow function that returns only the user ID; backups use a separate read-only role.

**Alternatives rejected.** Filtering only in application code: one mistake leaks data. A schema or database per user: migrations and the ticker grow with the number of users.

**Consequences.** Every request runs in a transaction that sets the user. `ticker` is a privileged role and its code stays small: `BYPASSRLS` also skips the write check, so composite keys only block references across users: it can still update any user's follow-up rows, its queries must filter by `user_id`, and its table grants limit the damage. Row-level security covers a forgotten filter, not SQL injection or a wrongly set user: `app` can set `app.user_id` itself, so it is set in one place, per transaction, from the authenticated session. Spike 3 covered only `commitment` and `ledger_entry`; the follow-up tables in spike 2 have no `user_id`, and `ticker` writes are untested. Spike 3 found that `app` can still edit `status`, `currency` and `kind` of its own commitments; Phase 1 closes that.

---

## ADR-14 — Channels and consent for messages to contacts

**Status.** Accepted (Phase 0). Whether to build on WhatsApp is an open owner decision (`HANDOFF.md`).

**Context.** The owner wants reminders and follow-ups to reach a user's contacts. A Telegram bot cannot message someone who never started it. WhatsApp allows a business to contact only people who gave their number and opted in, prohibits debt collection and peer-to-peer lending as categories, and requires approved templates outside a 24-hour window (notebook 10).

**Decision.**
1. A user links a Telegram or WhatsApp identity to their account before the service messages them there.
2. No automated message goes to a contact without the contact's own opt-in, stored per channel and revocable, and the user's approval. A phone number typed by the user is not consent.
3. Until the owner decides otherwise, no debt or repayment reminder is sent to a contact over WhatsApp. Meta prohibits the debt-collection category; that a friend's reminder falls under it is our inference, unconfirmed.
4. Nothing is designed to get around the platforms' terms.
5. The default, decided by the owner (2026-12-22): the app prefills a `wa.me` or Telegram link and the user taps send. Contacts are not asked to install or join anything. Points 2 and 3 cover automated sending only, which is not planned.

**Alternatives rejected.** Treating the user's configuration as the contact's consent: not permitted. Unofficial libraries to send from personal accounts: breach of terms.

**Consequences.** "Ask my friend for the money" cannot be automatic for someone who has not opted in. The user sends a prefilled link instead; the app cannot know whether it was sent. Whether a loan tracker is acceptable on WhatsApp at all is unconfirmed.
