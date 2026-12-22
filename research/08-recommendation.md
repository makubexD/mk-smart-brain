# Deliverable 8 — Scoring, decision questions and recommended architecture

**After Phase 0.** Option C stands, in Python; the ticker runs as a separate process from the API (ADR-13), which the "one backend process" wording below predates. Two things changed from the text below: the application is public and multi-user (ADR-13), so user accounts and per-user isolation are part of the core; and automatic debt reminders to contacts do not work as first described: a Telegram bot cannot message a contact who has not started it, and on WhatsApp it is high risk (our inference; ADR-14). Scores were computed for the single-user brief and were not redone.

## 1. Weighted scoring of existing projects

Weights are those given in section 13 of the brief. Scores are 0 to 5. Dimension scores come from the notebooks, where each has a one-line justification; the maturity score is derived in `02-repository-inventory.md`.

Scores for features that were only read in code were kept conservative. Only Vikunja, Donetick and tududi were run.

| Project | Memory 12% | Tasks 15% | Follow-up 15% | Financial 12% | People 8% | API 12% | Deploy 8% | Reliability 8% | Maturity 5% | Resources 3% | Licence 2% | **Weighted** |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| tududi | 3 | 4 | 2 | 0 | 2 | 4 | 3 | 3 | 3 | 3 | 4 | **2.70** |
| Vikunja | 2 | 4 | 2 | 0 | 1 | 4 | 4 | 3 | 4 | 4 | 3 | **2.64** |
| SiYuan | 4 | 2 | 1 | 1 | 1 | 4 | 3 | 3 | 4 | 3 | 2 | **2.42** |
| Monica (6.0 preview) | 3 | 1 | 2 | 0 | 4 | 4 | 3 | 3 | 2 | 3 | 2 | **2.32** |
| Logseq | 4 | 3 | 1 | 0 | 1 | 3 | 2 | 3 | 4 | 3 | 2 | **2.25** |
| Kindred | 3 | 1 | 2 | 2 | 3 | 3 | 3 | 2 | 1 | 2 | 1 | **2.18** |
| Donetick | 1 | 3 | 2 | 0 | 1 | 3 | 4 | 2 | 3 | 4 | 3 | **2.12** |
| Memos | 3 | 1 | 0 | 0 | 0 | 4 | 5 | 3 | 5 | 4 | 5 | **2.10** |
| PMS | 2 | 2 | 1 | 1 | 2 | 3 | 3 | 2 | 2 | 3 | 4 | **2.00** |
| Super Productivity | 1 | 3 | 1 | 0 | 0 | 2 | 2 | 3 | 5 | 3 | 5 | **1.80** |
| Nod | 2 | 1 | 2 | 0 | 1 | 2 | 3 | 3 | 2 | 1 | 5 | **1.72** |
| AppFlowy | 3 | 2 | 1 | 1 | 1 | 2 | 2 | 2 | 2 | 1 | 1 | **1.72** |
| n8n | 0 | 0 | 2 | 0 | 0 | 4 | 4 | 3 | 5 | 2 | 2 | **1.69** |
| OpenJarvis | 2 | 1 | 1 | 0 | 1 | 3 | 3 | 2 | 3 | 2 | 5 | **1.69** |
| Khoj | 3 | 0 | 1 | 0 | 0 | 3 | 3 | 2 | 2 | 2 | 2 | **1.47** |
| Dotstell | 3 | 2 | 0 | 0 | 2 | 2 | 1 | 2 | 1 | 2 | 2 | **1.45** |
| AFFiNE | 3 | 1 | 0 | 0 | 0 | 1 | 3 | 2 | 4 | 2 | 1 | **1.31** |
| Letta | 3 | 0 | 0 | 0 | 1 | 3 | 2 | 1 | 1 | 2 | 4 | **1.23** |
| offPIM | 2 | 2 | 0 | 0 | 1 | 1 | 2 | 1 | 0 | 4 | 3 | **1.16** |
| OpenUltron | 1 | 0 | 1 | 0 | 0 | 2 | 1 | 1 | 1 | 1 | 3 | **0.81** |

What the table shows:

- **The best existing project reaches 2.70 of 5, which is 54% of the requirement.**
- **No project scores above 2 on the follow-up engine, or above 2 on financial obligations.** Those two dimensions carry 27% of the weight.
- **n8n and OpenJarvis score low because they are infrastructure, not domain applications.** That is a statement about fit as a foundation, not about quality.

### Separate scores

These are judgements on a 0 to 5 scale, shown for the projects that remain relevant to the decision.

| Project | Existing functionality | Extensibility | Production maturity | Reuse feasibility | Long-term suitability as our foundation |
|---|---:|---:|---:|---:|---:|
| tududi | 3 | 3 | 3 | 3 (as a service) | 2 |
| Vikunja | 3 | 3 | 4 | 3 (as a service, API v2) | 1 |
| Donetick | 2 | 2 | 2 | 1 | 1 |
| Monica | 3 | 4 (6.0) | 1 | 1 | 1 |
| Memos | 2 | 4 | 5 | 3 (as a sidecar) | 1 |
| SiYuan | 3 | 4 | 4 | 2 | 1 |
| n8n | 4 (as automation) | 5 | 5 | 3 (as an adapter) | 1 |
| OpenJarvis | 3 (as an agent) | 4 | 2 | 2 (as an MCP client) | 1 |
| Nod | 3 (as an agent) | 2 | 2 | 1 | 0 |
| PMS | 3 | 2 | 2 | 1 | 1 |

A project can be good at what it does and still be the wrong foundation: Memos and n8n are the clearest cases.

## 2. The four architectures compared

Details are in `07-architecture-alternatives.md` and `06-acceptance-matrix.md`.

| | A — fork tududi | B — compose | C — own platform | D — hybrid |
|---|---|---|---|---|
| Scenarios covered by design | All, after replacing the scheduler and adding three modules | Fails C, H, I, K | All | All |
| Where the ledger lives | New module in a fork | Nowhere suitable | Core | Core |
| Sources of truth | One | Three | One | One |
| Minimum containers | 2 | 8–10 | 2 | 2 |
| Upstream burden | High | High | None | Low |
| Verdict | Rejected | Rejected | **Chosen as the core** | Chosen as the way to attach extras |

**Why A loses.** The parts of tududi that would be reused are the easy ones. The parts that decide whether the product works — ledger, follow-up engine, reliable delivery — would all be new code inside a fast-moving codebase with one maintainer.

**Why B loses.** There is no component that can hold the ledger, and reminders would exist in three systems with three behaviours. It fails the four scenarios that define the product.

**C versus D.** They share the same core. D only adds optional attachments at the edges. The recommendation is to build C and keep D's attachment points (MCP server, signed webhooks), so that an attachment can be added later without redesign.

## 3. The seventeen decision questions

1. **Is there an application that covers at least 80% of the requirements?**
   No. The best reaches 54% by weighted score, and none passes the partial-repayment, combined-overview or snooze scenarios.

2. **Is there a project we can fork without an unmanageable maintenance burden?**
   No. tududi is the closest and its churn, single maintainer and interleaved hosted-service code make a deep fork expensive. PMS has no tests. Vikunja, Donetick and Monica are AGPL and would need their core scheduling replaced.

3. **Which project has the strongest obligation-management model?**
   None has one. For task mechanics, Donetick has the best history and outbox design and tududi the best overall task backend. For a pending case with contact attempts, PMS issues.

4. **Which has the strongest memory architecture?**
   For structured, queryable personal knowledge: SiYuan and Logseq. For agent context continuity: Letta's block-plus-archival design, though that project is retired. None combines typed records, revision history and provenance.

5. **Which has the strongest relationship-management model?**
   Monica. Its 6.0 preview has directed relationship roles and a contact-resolution endpoint.

6. **Which has the strongest follow-up and scheduling implementation?**
   As engineering: Nod, then n8n. As a usable LLM-free reminder pipeline: Monica 6.0 by design and Donetick by observed restart behaviour. None supports a per-item policy with a stop condition.

7. **Is OpenJarvis the right AI foundation?**
   Not as a foundation. It is a reasonable optional agent that can call our backend as an MCP client. It is alpha, heavy, and its schedulers and memory should not be used for our data. A thin tool-calling layer of our own is the default; see ADR-03.

8. **Does OpenUltron provide anything valuable independently of its desktop experience?**
   No code. Three ideas: reminder delivery without an LLM, prepare-then-confirm for risky actions, and refusing to store secrets in memory.

9. **Is Nod a viable self-hosted, API-first alternative?**
   No. It is single-owner and agent-first, has no public API description, and cannot act without an LLM.

10. **Can Vikunja handle the task layer without becoming the source of truth for financial obligations?**
    Yes, as an external service through API v2 and webhooks, and only as a projection. It is not needed for any acceptance scenario, and it loses reminders during downtime, so it must never own follow-ups.

11. **Should we use Monica for people and relationship history?**
    No. Use a native person table with an external-reference column, and borrow Monica's relationship model.

12. **Should we use n8n or build our own scheduler?**
    Build our own for follow-up policies; it is a small, well-understood component when state is held in rows. Offer n8n as an optional adapter for integrations.

13. **Which components should be integrated through APIs, not forked?**
    Any of Vikunja, tududi, Memos, n8n or an external agent, if used at all. Nothing should be forked.

14. **Which capabilities need custom development?**
    The commitment model with completion conditions, the ledger, the follow-up policy engine with outbox, versioned memory with provenance, approvals, the person-centric overview, and the channel adapters tied to commitments.

15. **What is the smallest reliable architecture that supports every acceptance scenario?**
    One backend process and one PostgreSQL instance, with Telegram as the first channel and user accounts. Scenario E additionally needs a public HTTPS endpoint and a WhatsApp Business account.

16. **What are the expected operational and resource requirements on a Linux home server?**
    Two containers. Measured idle in Phase 0 on the owner's PC: about 119 MiB for a minimal Python service and PostgreSQL (`11-phase0-results.md`). The estimate, not yet checked under load or on the target server: under 1 GB of memory and one CPU core for the backend and PostgreSQL together. For reference, Vikunja measured about 111 MB idle and tududi about 150 MB for its Node process. A local language model is a separate and much larger cost, and was not estimated.

17. **What is the recommended implementation roadmap?**
    See `09-roadmap.md`. The smallest useful release is the data model, commitments, ledger, follow-up engine, notifications and a Telegram bot, with no AI.

## 4. Final recommendations

### Option A — Maximum reuse

tududi, unmodified, as the task, notes and capture application. A small custom "obligations" service holds people, ledger and follow-up policies in a separate schema of the same PostgreSQL server, linked to tududi tasks by ID and kept in step through tududi's webhooks.

```mermaid
flowchart TB
    User[User] --> TUI[tududi web UI and Telegram capture]
    User --> Bot[Obligations Telegram bot]
    TUI --> TD[tududi — unmodified]
    TD -- signed webhooks --> OB[Obligations service — custom<br/>people, ledger, follow-up, outbox]
    OB -- REST /api/v1 --> TD
    Bot --> OB
    Agent[Optional agent] -- MCP --> TD
    Agent -- MCP --> OB
    TD --> PG[(PostgreSQL: schema tududi)]
    OB --> PG2[(PostgreSQL: schema obligations)]
```

| | |
|---|---|
| **Components** | tududi; custom obligations service; PostgreSQL; optional agent |
| **Responsibilities** | tududi: tasks, notes, inbox, UI. Obligations service: counterparties, ledger, policies, reminders, approvals |
| **Technology stack** | tududi (Node, MIT); obligations service in Python; PostgreSQL |
| **Deployment** | Docker Compose, three containers |
| **Implementation complexity** | Medium. Smaller than the others at first, because the UI and notes exist |
| **Maintenance burden** | Medium to high. tududi upgrades can change the API or webhooks under us |
| **Main risks** | Two owners of "is this done"; tududi reminders and ours can both fire; substring-only search for memory; one upstream maintainer |
| **Scenarios supported** | A, B, C, D, F, I, J, K through the obligations service; G partially; H only for records the service knows; E and L need the same extra work as the other options |
| **Still to build** | Ledger, follow-up engine, outbox, people, approvals, sync with tududi, Telegram bot for obligations |

### Option B — Balanced hybrid

The owned core, with an existing agent and existing automation attached at the edges.

```mermaid
flowchart TB
    User[User] --> TG[Telegram]
    User --> PWA[PWA]
    TG --> Agent[External agent, e.g. OpenJarvis<br/>language understanding, channels]
    Agent -- MCP tools --> Core
    PWA --> Core
    subgraph Core[Owned backend]
        API[REST API and MCP server]
        Dom[People, memory, commitments, ledger, follow-up, outbox, approvals]
    end
    Core -- signed webhooks --> N8N[n8n — long-tail integrations]
    N8N -- REST --> Core
    Core --> PG[(PostgreSQL)]
    Core --> Direct[Direct notification channels]
```

| | |
|---|---|
| **Components** | Owned backend; PostgreSQL; an external agent; n8n; optionally Vikunja or tududi as a task projection |
| **Responsibilities** | Core: all records, rules, schedules and delivery. Agent: conversation and intent. n8n: integrations the core does not implement |
| **Technology stack** | Python backend; PostgreSQL; OpenJarvis (Python and Rust, Apache-2.0); n8n (Sustainable Use License) |
| **Deployment** | Docker Compose, four to six containers |
| **Implementation complexity** | High. The whole core, plus integration with each attachment |
| **Maintenance burden** | Medium. The core is ours; each attachment has its own upgrade schedule |
| **Main risks** | The agent is alpha software with one shared API key; two paths to the user (agent channels and core notifications) that must not duplicate; n8n's licence if this is ever offered to others |
| **Scenarios supported** | All, by design. J holds because the core never depends on the agent |
| **Still to build** | The entire core; MCP server; approval flow; PWA |

### Option C — Full ownership

The owned core, with its own thin AI module and its own adapters. Existing projects contribute libraries and patterns, not running services.

```mermaid
flowchart TB
    User[User] --> TG[Telegram adapter]
    User --> PWA[PWA]
    User --> WA[WhatsApp adapter — later]
    TG --> API
    PWA --> API
    WA --> API
    Other[Any MCP client] --> MCP[MCP server]
    MCP --> API
    subgraph Backend[One backend process]
        API[REST API + OpenAPI] --> Dom[People · Memory · Commitments · Ledger<br/>Follow-up policies · Approvals · Search]
        Tick[Ticker] --> Dom
        Dom --> Out[Outbox]
        Work[Delivery worker] --> Out
        AI[AI module — optional] --> API
    end
    Backend --> PG[(PostgreSQL)]
    AI -. optional .-> LLM[Local or hosted model]
    Work --> TG
    Work --> WA
```

| | |
|---|---|
| **Components** | One backend service; PostgreSQL; optional model endpoint |
| **Responsibilities** | Everything in one place. The AI module translates language into API calls and has no authority of its own |
| **Technology stack** | Python, FastAPI, SQLAlchemy and Alembic, PostgreSQL with full-text search, `python-dateutil` for recurrence rules, `dateparser` for dates in Spanish and English, the official MCP Python SDK, an OpenAI-compatible client for the optional model. A PostgreSQL-backed queue library (Procrastinate) only if job variety grows |
| **Deployment** | Docker Compose, two containers, one volume |
| **Implementation complexity** | High, and the same core as Option B. Less integration work, more UI work |
| **Maintenance burden** | Low for operations. All feature work is ours |
| **Main risks** | Scope: building a general task manager by accident. No ready-made UI until the PWA exists. One person's bus factor |
| **Scenarios supported** | All, by design |
| **Still to build** | Everything in `09-roadmap.md` |

## 5. Overall winner: Option C, with Option B's attachment points kept open

**Build the owned backend of Option C. Expose an MCP server and signed webhooks from the start, so that the attachments of Option B remain possible without redesign.**

Reasons:

1. **The work that decides success is custom in every option.** The ledger and follow-up engine carry 27% of the weight and no project scores above 2 on either. Options A and B do not reduce that work; they add synchronisation on top of it.
2. **Reuse would cover only the low-risk parts.** A task list, a notes screen and a chat loop are the cheap parts. The price of reusing them is a second source of truth (Option A) or extra services with their own failure modes (Option B).
3. **It is the smallest architecture that passes every scenario:** two containers and one database to back up.
4. **Scenarios I and J are satisfied by construction.** All schedule state is in rows, and no model is in the firing path.
5. **Every agent scheduler examined fails the "AI is optional" principle,** so the scheduler has to be ours whichever option is chosen.
6. **The decision is cheap to revisit.** With MCP and webhooks in place, attaching OpenJarvis, n8n or a task UI later is additive.

What this choice costs:

- **No interface on day one.** The Telegram bot comes first; the PWA follows.
- **No community.** Bugs in the core are ours alone.
- **Discipline is needed on scope.** Recurring chores, calendars and project management are out until the acceptance scenarios pass.

### Components

| Decision | Items |
|---|---|
| **Develop** | Commitments, ledger, follow-up policies and ticker, outbox and delivery, memory with revisions, people, approvals, REST API, MCP server, Telegram adapter, PWA, WhatsApp adapter |
| **Reuse as libraries** | FastAPI, SQLAlchemy, Alembic, python-dateutil, dateparser, MCP SDK, PostgreSQL full-text search and optionally pgvector |
| **Reuse as patterns** | See the table at the end of `04-architecture-analysis.md` |
| **Optionally attach later** | An external agent over MCP; n8n over webhooks; Memos or a task app as a one-way projection |
| **Avoid** | Forking anything. Agent-framework schedulers and memory for our records. Unofficial WhatsApp libraries (Baileys, whatsapp-web.js). Monica, AFFiNE, AppFlowy, Khoj, Letta, OpenUltron, Nod, PMS, Dotstell and offPIM as components |
| **External dependencies** | Telegram Bot API; optionally a model provider or local model; later, the WhatsApp Cloud API |

### Main technical risks

| Risk | Mitigation |
|---|---|
| Time-zone and recurrence edge cases in the ticker | Controllable clock in tests; a 90-day simulated run as an acceptance test |
| Duplicate or lost notifications around crashes | Unique attempt keys; outbox; at-least-once delivery with a documented trade-off |
| The model recording or closing something wrongly | The model has no write authority; approvals for ledger entries, cancellation and outbound messages |
| WhatsApp policy and cost | Terms read in Phase 0 (`notebook/10`); default to reminding the owner with a pre-filled link |
| Python memory footprint on a small server | Measured idle in Phase 0; measure again on the target server |
| One user seeing another's data | Forced row-level security and separate database roles (ADR-13) |
| Platform terms against reminding contacts | Opt-in only; no debt reminders to contacts over WhatsApp (ADR-14) |
