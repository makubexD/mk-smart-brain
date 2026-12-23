# Deliverable 6 — Acceptance test matrix

Scenario letters refer to section 6 of the brief.

Legend: **Full** — supported as designed. **Partial** — some expected behaviours are missing. **Custom** — requires custom development on top. **No** — unsupported.

## 1. Existing projects as they are today

This table shows the best individual candidates only; projects that fail nearly every row are in the notebooks.

Results marked ✔ were observed by running the application. All others are from code reading.

| Scenario | Vikunja | tududi | Donetick | Monica 6.0 | Nod | OpenJarvis | n8n |
|---|---|---|---|---|---|---|---|
| A — daily until paid | Partial (overdue webhook; cadence fixed per user) ✔ | Partial (hard-coded cadence) ✔ | Partial (five reminders at most) ✔ | Partial (no daily cadence) | Partial (LLM-dependent) | Custom | Custom |
| B — pay brother, amount later | Partial (no person, no amount field) ✔ | Partial | Partial | Custom | Partial | Custom | Custom |
| C — loan with partial repayments | Custom | No | Custom | No | No | No | Custom |
| D — provider invoice follow-up | Partial | Partial | Partial | Partial | Partial | Custom | Custom |
| E — scheduled WhatsApp to a third party | No | No | No | No | No (owner-to-assistant only) | Custom (text only, no templates) | Custom (nodes exist) |
| F — permanent memory | Partial (as a task or description) | Full ✔ | No | Partial (note on a contact) | Partial | Partial (1,000-fact cap) | No |
| G — retrieval with sources | Partial | Partial (substring search) ✔ | No | Partial | Partial | Partial | No |
| H — everything owed, owing, awaited | Custom | No | Custom | No | No | No | Custom |
| I — server recovery | No (reminder lost in outage) ✔ | Full for one-shot reminders ✔ | Full for the tested case ✔ | Full by design | Full by design | Partial ✔ | Partial (missed runs skipped by default) |
| J — AI outage | Full | Full ✔ | Full | Full | No | No | Full |
| K — snooze until Friday, then daily | No | No ✔ | No (stale reminders) ✔ | No | No | No | Custom |
| L — ambiguous request | n/a (no language layer) | n/a | n/a | n/a | Partial (LLM behaviour) | Partial (LLM behaviour) | n/a |

**No existing project passes scenarios C, H or K.** These are the scenarios that define the product.

## 2. Candidate architectures

The four architectures are described in `07-architecture-alternatives.md`.

| Scenario | A — extend one project (tududi fork) | B — compose (agent + Vikunja + Monica) | C — own platform | D — hybrid (own core + optional adapters) |
|---|---|---|---|---|
| A — daily until paid | Custom: make cadence configurable | Partial: overdue webhook, fixed cadence | Full | Full |
| B — amount added later | Custom: add counterparty and amount | Partial: person in Monica, task in Vikunja, link by convention | Full | Full |
| C — partial repayments | Custom: new ledger module in the fork | Custom: nowhere to put the ledger | Full | Full |
| D — provider invoice | Custom | Partial | Full | Full |
| E — WhatsApp to third party | Custom | Custom | Full within Meta's rules | Full within Meta's rules |
| F — permanent memory | Full (notes) | Partial: agent memory is capped or unstructured | Full | Full |
| G — retrieval with sources | Custom: add full-text search | Partial | Full | Full |
| H — combined overview | Custom | No: data in three systems | Full | Full |
| I — server recovery | Partial: at-most-once reminders | No: Vikunja loses reminders; agent scheduler varies | Full | Full for the core; adapters recover independently |
| J — AI outage | Full | Partial: depends on which agent owns the schedule | Full | Full |
| K — snooze then resume | Custom | No | Full | Full |
| L — ambiguity | Custom | Partial | Full | Full |

"Full" for architectures C and D means the design in `05-domain-model.md` covers the scenario. Nothing is built, so these are design claims to be proven by the tests listed in `09-roadmap.md`.

## 3. What is missing, by scenario

| Scenario | Gap in every existing project |
|---|---|
| A | A per-item follow-up cadence that stops on a condition |
| B | A commitment that can exist without an amount and be linked to a person |
| C | An append-only ledger with a computed balance |
| D | A commitment closed by an event ("invoice received") with an attachment, plus a log of attempts |
| E | Opt-in records, template handling, approval before sending, delivery tracking and dedup, all tied to one commitment |
| F, G | Versioned facts with provenance and real full-text search in the same system as commitments |
| H | A single query across payables, receivables and awaited items, grouped by person |
| I | Schedule state held entirely in rows, with a stated misfire policy |
| K | Pause-until on a policy without rebuilding it |
| L | A backend that accepts incomplete records and reports what is missing, so the language layer need not guess |
