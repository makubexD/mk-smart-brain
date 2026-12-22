# Deliverable 3 — Feature-by-feature comparison

Evidence for every row is in the notebook named in the last column, with file paths and line numbers.

Classification used throughout:

- **Verified** — the application was run here and the behaviour observed.
- **Code** — implemented according to the source, not run.
- **Partial** — exists but does not meet the requirement as stated.
- **Custom** — requires custom development.
- **No** — not supported.

Only Vikunja, Donetick and tududi were run, plus the OpenJarvis task scheduler in isolation.

## 1. Memory and knowledge management

| Capability | Who has it, and how | Out of the box | Reuse verdict | Notebook |
|---|---|---|---|---|
| Free-form notes | Memos (memo rows), tududi (notes; **Verified**), SiYuan (blocks), Logseq (blocks), Monica 6.0 (notes per contact), PMS (notes with categories) | Yes in each | As an optional sidecar only | 04, 06, 07, 08 |
| Structured records and custom fields | SiYuan attribute views and Logseq typed properties (**Code**); Vikunja has none — extra JSON keys are silently dropped (**Verified**) | SiYuan and Logseq only | Ideas: typed properties | 03, 07 |
| Full-text search | SiYuan SQLite FTS5 (**Code**); Memos is `LIKE` filtering, not full-text (**Code**); tududi substring search (**Verified**); PMS searches note titles and file names only | Partial everywhere except SiYuan | Use PostgreSQL full-text search | 04, 06, 07, 08 |
| Semantic search | Khoj (pgvector, mandatory torch); Memos optional, ranked in memory; Letta archival passages | Requires heavy dependencies | Optional pgvector later | 06 |
| Backlinks and graph | SiYuan, Logseq (**Code**); Dotstell has one polymorphic edge table | Yes in the note apps | Idea: a single typed `link` table | 07, 08 |
| Version history of a fact | Letta block history (**Code**); Memos has none; OpenJarvis evicts oldest facts beyond 1,000 | Mostly absent | Custom: `memory_revision` | 01, 06 |
| Provenance (where a fact came from) | OpenJarvis connector chunk store has provenance fields; Khoj memories have none | Rare | Custom: `source` on every record | 01, 06 |
| Attachments | Vikunja (**Verified**), Memos, PMS (polymorphic file-to-module table), tududi | Yes | Custom, simple | 03, 06, 08 |
| OCR | None found in any candidate | No | Out of scope until needed | — |
| Separation of permanent facts from tasks | Only the note apps, by being a different app. No candidate holds both in one model with a clear boundary | No | Custom: `memory` versus `commitment` | all |

## 2. Tasks and obligations

| Capability | Who has it, and how | Out of the box | Reuse verdict | Notebook |
|---|---|---|---|---|
| One-time tasks, due dates, priority | Vikunja, tududi, Donetick (**Verified**); Super Productivity, Logseq (**Code**) | Yes | Covered by any of them | 03, 04, 07 |
| Recurring tasks | Vikunja reopens the same row with shifted dates and overwrites `done_at`, keeping no history (**Verified**). tududi advances in place with a completion log (**Verified**). Donetick writes a history row per completion, skip or reschedule (**Verified**). Super Productivity creates instances with deterministic IDs (**Code**) | Yes, with different semantics | Ideas from Donetick and Super Productivity | 03, 04 |
| Monthly recurrence correctness | Vikunja drifts: 31 Jan → 28 Feb → 28 Mar (**Verified**). Kindred uses +30 days (**Code**) | Flawed in both | Use RFC 5545 rules | 03, 05 |
| Multiple reminders | Vikunja (bare timestamps, fire once; **Verified**); Donetick (capped at five offsets per occurrence; a sixth corrupts the record; **Verified**) | Partial | Custom | 03 |
| Snooze or defer | tududi `defer_until` cannot be later than the due date (**Verified**). Donetick snooze leaves stale reminder rows (**Verified**). Kindred has snooze (**Code**). Vikunja has none | Partial at best | Custom: `paused_until` | 03, 04, 05 |
| Dependencies and relations | Vikunja has 11 relation kinds (**Verified**) | Yes | Idea | 03 |
| Partial completion | Donetick sub-tasks; nothing for partial monetary completion anywhere | No | Custom (ledger) | 03 |
| Counterparty on a task | None of the task apps links a task to a person as the party who owes or is owed | No | Custom | 03, 04 |
| Completion history | Donetick (**Verified**), tududi (**Verified**); Vikunja none for repeating tasks | Partial | Custom: `event` log | 03, 04 |
| Partial-update safety | Vikunja API v1 update is full-replace: `{"done": true}` wiped the repeat setting, then the due date and reminders (**Verified**). API v2 merge-patch preserved them | Hazard for integrators | Use v2 only if Vikunja is ever integrated | 03 |

**The distinction the brief asks about** — a recurring task that creates occurrences versus one outstanding obligation that is nudged repeatedly — is not modelled as such by any candidate. Two get close by a side route: Vikunja's overdue webhook and tududi's overdue re-notification both repeat for an undone task, and neither cadence is configurable per task.

## 3. Follow-up engine

| Capability | Who has it, and how | Out of the box | Reuse verdict | Notebook |
|---|---|---|---|---|
| Repeat until done | Vikunja: daily `task.overdue` webhook at the user's configured time (one firing **Verified**; daily repeat from code). tududi: overdue tasks re-notified until done, hard-coded cadence (**Verified**). Donetick: the nagging query has no caller (**Code**) | Partial | Custom policy engine | 03, 04 |
| Configurable cadence per item, changing after the deadline | None | No | Custom: policy phases | — |
| Pause for a period | None in the form required | No | Custom | — |
| Escalation after N attempts | None | No | Custom | — |
| Persistent schedule state | Nod: transactional enqueue with revision fencing (**Code**). n8n: database-backed scheduled tasks claimed with `SKIP LOCKED` (**Code**). Monica 6.0: rule → occurrence → notification, swept from the database (**Code**). Donetick: persisted outbox with a sent flag (**Verified**). OpenJarvis: one of its two schedulers persists to SQLite (**Verified**); the other keeps the next fire time in memory | Varies | Patterns from Nod, Monica, Donetick | 01, 02, 03, 05 |
| Recovery after downtime | Donetick delivered a missed reminder once after restart (**Verified**). tududi did the same (**Verified**). Vikunja lost both a reminder and an overdue tick during a 95-second outage (**Verified**). OpenJarvis fired a missed run exactly once (**Verified**). n8n skips missed runs by default (**Code**) | Varies | Custom, using the Donetick and Nod patterns | 01–04 |
| Idempotent firing | Nod unique run keys; n8n `(job, scheduledFor)` key; Monica `generation_key`; Super Productivity deterministic occurrence IDs (all **Code**) | Yes in those | Pattern: unique `(policy, scheduled_for)` | 02, 04, 05 |
| Delivery failure handling | tududi webhooks retry (**Code**); Donetick marks failed sends as sent (**Code**); OpenJarvis marks a one-shot task completed when the LLM fails (**Verified**) | Weak | Custom: outbox with retry | 01, 03, 04 |
| Time zones | Nod per schedule; n8n per workflow; Monica freezes the zone on the rule; OpenJarvis compares one-shot timestamps as strings, so a future time with a `-05:00` offset fired immediately (**Verified**) | Varies | Store the IANA zone on the policy | 01, 02, 05 |
| Works without an LLM | Vikunja, Donetick, tududi, Monica, n8n: yes. Nod, OpenJarvis, Khoj: every scheduled run is an LLM call | — | Hard requirement; excludes the agent schedulers | 01, 02, 06 |

## 4. Financial obligations

| Capability | Who has it, and how | Out of the box | Reuse verdict | Notebook |
|---|---|---|---|---|
| Money lent or owed | PMS `MyPaymentsOwed`: free-text target, float amount, `owedByMe` flag (**Code**). Monica 4.x `debts`; Monica 5.x `loans` with a `settled` boolean; Monica 6.0 has none (**Code**). Kindred `debt` (**Code**) | Flat records only | Avoid these models | 05, 08 |
| Partial repayments | Kindred has a `debt_payment` table and a computed paid amount, but no route creates a payment (**Code**). Everywhere else a repayment means overwriting the amount | No | Custom ledger | 05, 08 |
| Balance computed from transactions | Kindred schema only | No | Custom | 05 |
| Decimal precision | PMS uses floats and truncates to integer on write. Kindred uses floats | No | `NUMERIC` in PostgreSQL | 05, 08 |
| Link to a person record | PMS target is a free string. Monica links debts to contacts | Monica only | Custom | 05, 08 |
| Corrections, reversal, evidence | None | No | Custom | — |
| Per-person totals | Raw rows through the Monica 4.x API; nothing elsewhere | No | Custom query | 05 |
| Reusable accounting model | Firefly III and others were reviewed as references only; pgledger is the closest pattern for an in-database append-only ledger | — | Pattern only | 09 |

No candidate provides a reusable ledger.

## 5. People and relationships

| Capability | Who has it, and how | Out of the box | Reuse verdict | Notebook |
|---|---|---|---|---|
| Contacts with details | Monica (all lines), Kindred, PMS, Dotstell, tududi (basic; **Verified**) | Yes | Native table is simpler than syncing | 04, 05, 08 |
| Typed, directed relationships | Monica 6.0 (`role_a` / `role_b`) | Monica only | Idea | 05 |
| Interaction history and timeline | Monica; PMS issue contacts (dated contact attempts) | Yes | Ideas | 05, 08 |
| Resolving a spoken reference to a contact | Monica 6.0 `contacts/resolve` endpoint (**Code**) | Monica only | Idea | 05 |
| "What does my brother owe me?" | Not answerable in any candidate without custom work | No | Custom | 05 |

## 6. Integrations and communication

| Channel | Official integrations found | Unofficial or risky | Notes | Notebook |
|---|---|---|---|---|
| Telegram | OpenJarvis (long polling with an allow-list), tududi (per-user bot, inbox capture), Donetick, n8n nodes, Monica 6.0 (needs configuration) | — | Removed from Memos in April 2024 | 01, 02, 04, 05, 06 |
| WhatsApp | n8n (Cloud API only). OpenJarvis and Nod each ship both a Cloud API path and an unofficial Baileys path | Baileys in OpenJarvis and Nod | OpenJarvis's official path sends plain text only, with no templates. Nod's WhatsApp is owner-to-assistant only | 01, 02 |
| Email | Khoj (only channel), Monica, Vikunja, n8n | Nod routes email through a hosted proxy | — | 02, 03, 05, 06 |
| Outbound webhooks | Vikunja (26 events, HMAC-signed; **Verified**), tududi (signed, with retries), Memos (signed, but an in-memory queue that drops when full) | — | Monica has none | 03, 04, 05, 06 |
| REST API with OpenAPI | Vikunja, Memos, n8n, Monica 6.0; partial in tududi (31 paths) and Donetick (56 of 155 routes) | — | Nod, AFFiNE and PMS have none | 02–08 |
| MCP server | Memos, tududi, Monica 6.0 (317 tool classes), Dotstell (read-only), AFFiNE (write tools in development builds only) | — | OpenJarvis and Khoj are MCP clients | 01, 04–08 |
| Human approval | n8n send-and-wait (Telegram, WhatsApp); Nod approval state machine; OpenJarvis approval queue, wired to five action types only | — | Idea: approval with an "uncertain" outcome | 01, 02 |
| Mobile | Super Productivity and Logseq native apps; Vikunja and tududi responsive web | — | Not a backend concern | 03, 04, 07 |

### WhatsApp Cloud API

Meta's own documentation pages were not reachable from the research environment. The points below come from search excerpts and vendor documentation and must be confirmed in Phase 0. Details and sources: `notebook/09`.

- **Only official route:** the Cloud API. The on-premises API was reported sunset in October 2025.
- **Messaging rules:** free-form messages only within 24 hours of the recipient's last message. Outside that window, only pre-approved templates. Recipient opt-in is required.
- **Pricing:** per message, by category and country. Reported Peru rates: marketing about USD 0.07; utility and authentication USD 0.02 or 0.03 depending on the source.
- **Policy risk:** general-purpose AI assistants were reported barred from the Business API from January 2026, and no clause permitting personal, non-business use was found.
- **A daily nudge to a third party** is technically a template message, needs their opt-in, and risks blocks and a quality downgrade.
- **Telegram** is free, needs no inbound port with long polling, and is the better first channel. Bots cannot start a conversation; the owner must message the bot first.
