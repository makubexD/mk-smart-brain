# Deliverable 7 — Architecture alternatives

Four competing architectures, as required by section 8 of the brief. The comparison and the choice are in `08-recommendation.md`.

## Architecture A — Extend an existing project

### Strongest candidate

**tududi**, by weighted score (2.70 of 5; see `08-recommendation.md`). It is the only candidate that is a real server backend, runs on PostgreSQL, has an MIT licence, and already has tasks, notes, people (basic), an inbox, API tokens, signed webhooks, a Telegram bot and an MCP server.

Vikunja scores almost the same (2.64) but is AGPL, has no custom fields and loses reminders during downtime. PMS is the only one with a money module, and that module is the thing to avoid.

```mermaid
flowchart TB
    subgraph Fork[tududi fork]
        API[Express REST API] --> Tasks[Tasks, notes, projects, inbox — reused]
        API --> New1[NEW: commitments with counterparty]
        API --> New2[NEW: ledger]
        API --> New3[NEW: follow-up policies, attempts, outbox]
        Cron[node-cron — MODIFIED] --> New3
    end
    Fork --> PG[(PostgreSQL)]
    TG[Telegram bot — reused] --> API
    AI[Optional AI via existing MCP server] --> API
```

| Question | Answer |
|---|---|
| Modules reused | Tasks, notes, projects, tags, inbox, auth and API tokens, webhooks, Telegram capture, MCP server, web UI |
| Modules modified | Task model (counterparty, completion condition), scheduler (per-item policy in place of hard-coded cadence), reminder delivery (at-most-once today), search (substring today) |
| New modules | Ledger, follow-up policy engine, notification outbox, approvals, event log, memory revisions |
| Can the schema accommodate our domain? | Only by adding tables. Nothing in the existing schema models money or policies |
| Licence | MIT; a fork may be open or closed |
| Can upstream be tracked? | Poorly. 417 commits in 90 days, one effective maintainer, hosted-service billing code interleaved. The modified files (task model, scheduler) are the ones upstream changes most |
| Language | Node. The brief prefers Python or Go; this is a preference, not a blocker |

- **Advantages:** a working UI and Telegram capture on day one.
- **Disadvantages:** the hard parts are all new code written inside someone else's fast-moving structure; the reused parts are the easy ones. Reliability of the core would depend on patterns (at-most-once reminders) that have to be replaced anyway.
- **Operational complexity:** low (two containers).
- **Data ownership:** full.
- **Migration:** leaving later means exporting from a schema we only half control.

## Architecture B — Compose mature projects

The brief lists five combinations. The findings rule out or reshape each.

| Combination | Finding |
|---|---|
| OpenJarvis + Vikunja + Monica | No component can hold the ledger. Monica's stable line is unmaintained and its preview has no money model. Vikunja loses reminders during downtime |
| OpenJarvis + Super Productivity + Monica | Super Productivity has no server-side logic to integrate with |
| OpenJarvis + custom obligation service + n8n | Viable, and is really Architecture D with n8n owning schedules. n8n would then hold business rules outside the backend |
| Khoj + Vikunja + Monica | Khoj is in declared maintenance mode and its automations need the LLM |
| Nod + dedicated financial backend | Nod's scheduler can only trigger LLM turns, and its WhatsApp is owner-to-assistant only |

The most defensible version of B:

```mermaid
flowchart TB
    User[User via Telegram] --> Agent[OpenJarvis<br/>agent, channels]
    Agent -- API token --> Vik[Vikunja<br/>tasks, overdue webhooks]
    Agent -- API key --> Mon[Monica<br/>people, notes]
    Agent --> Mem[Agent memory]
    Vik -- webhooks --> Glue[Glue service or n8n]
    Glue --> Agent
    Vik --> DB1[(Database 1)]
    Mon --> DB2[(Database 2)]
    Agent --> DB3[(Files and SQLite)]
```

| Concern | Assessment |
|---|---|
| Data synchronisation | Three stores with no shared identifiers. A person in Monica and a task in Vikunja are linked only by text. Monica has no outbound webhooks |
| Duplicated responsibilities | Reminders exist in Vikunja, Monica and the agent's scheduler, with three different semantics |
| Authentication | Three separate credential systems |
| Event propagation | Vikunja's event bus is in memory; events during downtime are lost |
| Failure handling | A failure in any one of three services breaks a scenario, and nothing owns the retry |
| Ledger | Has no home. It would end up as text in task descriptions or in agent memory, which rule 8 of the brief forbids |

- **Advantages:** least code to write; three existing UIs.
- **Disadvantages:** fails scenarios C, H, I and K; AGPL on two components (acceptable as separate services, see ADR-12); highest container count.
- **Operational complexity:** high. Roughly eight to ten containers across three stacks.
- **Data ownership:** full, but fragmented across three schemas.
- **Migration:** each upstream's upgrade schedule becomes ours.

## Architecture C — Build our own platform

A modular monolith: one deployable service, with bounded contexts as internal modules that talk through defined interfaces.

```mermaid
flowchart TB
    subgraph Clients
        TG[Telegram adapter]
        PWA[PWA]
        WA[WhatsApp adapter]
        MCPc[Any MCP client or agent]
    end
    Clients --> API[REST API + OpenAPI<br/>API keys, idempotency keys]
    MCPc --> MCP[MCP server]
    MCP --> API
    subgraph Core[Backend process — modular monolith]
        API --> ID[Identity and auth]
        API --> PPL[People and relationships]
        API --> MEM[Memory]
        API --> CMT[Commitments]
        API --> LED[Ledger]
        API --> FUP[Follow-up policies]
        API --> SRCH[Search]
        API --> APR[Approvals]
        TICK[Ticker] --> FUP
        FUP --> OUT[Notification outbox]
        WRK[Delivery worker] --> OUT
        AIO[AI orchestration — optional module] --> API
    end
    Core --> PG[(PostgreSQL)]
    WRK --> Chan[Channel adapters]
    AIO -. optional .-> LLM[Local or hosted model]
```

- **Advantages:** every acceptance scenario is covered by design; one database, one backup, one place for business rules; two containers; no upstream to track; licence is ours to choose.
- **Disadvantages:** everything is ours to build, including a UI. No community to fix bugs.
- **Operational complexity:** lowest.
- **Data ownership:** full, in one schema.
- **Migration:** none inbound; outbound export is a requirement of Phase 10.

Why not microservices: there is one user, one database and no component with independent scaling or release needs. The follow-up ticker, the ledger and commitments must change in one transaction, which a service boundary would make harder.

## Architecture D — Hybrid

The owned core of Architecture C, plus existing software attached at the edges where it has proved suitable. The core never depends on an attachment being up.

```mermaid
flowchart TB
    subgraph Edge[Optional, replaceable]
        Agent[External agent<br/>OpenJarvis or other MCP client]
        N8N[n8n<br/>long-tail integrations]
        Tasks[Vikunja or tududi<br/>task UI as a projection]
    end
    subgraph Core[Owned core — same as Architecture C]
        API[REST API] --- MCP[MCP server]
        API --- Dom[People, memory, commitments, ledger, follow-up, outbox]
    end
    Agent -- MCP tools --> MCP
    N8N -- REST and webhooks --> API
    Core -- signed webhooks --> N8N
    Core -- one-way sync --> Tasks
    Core --> PG[(PostgreSQL)]
```

The example in the brief, evaluated piece by piece:

| Proposed piece | Finding | Role in D |
|---|---|---|
| OpenJarvis for AI | Usable only as an external MCP client. Alpha, heavy dependencies, one shared API key, compose file without a data volume | Optional; compare with lighter options first (ADR-03) |
| PostgreSQL for records | Supported by every finding | Core |
| Vikunja for general tasks | Works as an external service through API v2 and webhooks. Cannot hold money; loses reminders in downtime; AGPL | Optional one-way projection for people who want its UI. Not a source of truth |
| Custom obligation and ledger module | Required in every architecture | Core |
| Dedicated scheduler | Required; no reusable one found that is free of an LLM dependency and holds per-item policies | Core |
| n8n for external integrations | Suitable for personal self-hosting as an adapter. Sustainable Use License restricts offering it to others | Optional, over webhooks |

- **Advantages:** same scenario coverage as C; an existing agent and task UI can be attached without writing them.
- **Disadvantages:** every attachment adds containers, a sync path and an upgrade schedule. A task projection needs conflict rules. The attachments cover only low-weight needs.
- **Operational complexity:** from two containers (core only) to six or more with everything attached.
- **Data ownership:** full; projections are disposable copies.
- **Migration:** attachments can be removed without touching the core.

## Side-by-side

| | A — fork tududi | B — compose | C — own platform | D — hybrid |
|---|---|---|---|---|
| Custom code for ledger and follow-up | Yes | Yes, with no good home | Yes | Yes |
| Custom code for UI | Little | None | PWA and bot | PWA and bot, or attach a task UI |
| Scenarios passed by design | All, after heavy modification | Fails C, H, I, K | All | All |
| Containers (minimum) | 2 | 8–10 | 2 | 2, more with attachments |
| Upstream maintenance burden | High | High, three upstreams | None | Low, edges only |
| Licence constraints on our code | None (MIT) | None if kept as separate services | None | None if attachments stay separate services |
| Single source of truth | Yes | No | Yes | Yes |
