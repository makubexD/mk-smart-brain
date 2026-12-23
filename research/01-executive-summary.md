# Deliverable 1 — Executive research summary

Research completed 2026-12-22. Nothing has been built.

## Conclusion

**No existing project covers the requirement, and none is worth forking. The recommendation is to build a small backend of our own on PostgreSQL, and to reuse the examined projects as libraries, patterns and optional attachments.**

The best existing project scores 54% against the weighted criteria. No project scores above 2 out of 5 on the follow-up engine or on financial obligations, which together carry 27% of the weight.

## What we are building

A self-hosted backend that remembers things and keeps following up on commitments until they are really finished. Its distinguishing behaviours are:

- **One outstanding obligation, nudged repeatedly,** as opposed to a recurring task that creates new occurrences.
- **Money tracked as a transaction history,** so a loan with partial repayments is never shown as complete.
- **Follow-ups that survive restarts and do not need AI.**

## What already exists

Twenty repositories were examined in source code. Three were run and exercised through their APIs: Vikunja, Donetick and tududi. The rest were read, not run, because no Docker daemon was available.

| Area | Finding |
|---|---|
| Task managers | Vikunja and tududi are capable backends. Neither has a counterparty, an amount, or a per-item follow-up policy. When run, Vikunja lost a reminder during a 95-second outage and overwrote completion history on repeating tasks |
| Money owed | Every model found is a flat row with an editable amount or a settled flag (Personal Management System, Monica). Kindred has a payments table that nothing writes to. None computes a balance from transactions |
| AI assistants | OpenJarvis, Nod and Khoj all make every scheduled run a language-model call, so follow-ups stop when the model is unavailable. Their memory is capped or unstructured text |
| People | Monica has the best relationship model, but its stable line has been untouched since 2024 and its current line is a preview rewrite |
| Knowledge apps | AFFiNE's server and AppFlowy's official server builds are not open source. SiYuan and Logseq have good models and no follow-up or ledger |
| Automation | n8n is solid infrastructure, but per-item state would still have to live in our backend |

## Strongest candidates, and for what

| Role | Best candidate | Verdict |
|---|---|---|
| Whole product | none | — |
| Fork base | tududi (2.70 of 5) | Rejected: the reusable parts are the easy ones |
| Task service through an API | Vikunja or tududi | Optional projection only |
| People | Monica | Borrow the model, not the software |
| Optional agent | OpenJarvis, through MCP | Optional; compare with lighter options first |
| Optional integrations | n8n | Optional adapter; personal use only under its licence |

## What is missing everywhere

1. A commitment that stays open until a stated condition is met.
2. An append-only ledger with a computed outstanding balance.
3. A follow-up policy per item: cadence, change after the deadline, pause, escalation, stop condition.
4. Schedule state held entirely in database rows, with a defined rule for missed runs.
5. Versioned personal facts with a source reference, in the same system as commitments.
6. One overview of everything owed, owing and awaited, grouped by person.
7. An approval step that stops a language model from recording payments or closing obligations by itself.

## What to reuse

- **Patterns:** Donetick's persisted notification outbox; Nod's transactional scheduling with a skip record for missed runs; Monica's rule → occurrence → notification pipeline and relationship roles; Super Productivity's deterministic occurrence IDs and pause-with-resume; Personal Management System's pending case with dated contact attempts.
- **Libraries:** standard Python or Go components for the API, migrations, recurrence rules, date parsing and MCP. See `08-recommendation.md`.
- **Nothing as copied source code.** Six of the candidates are AGPL and three have non-open terms.

## Should we build from scratch?

Yes for the core, because the core is exactly what does not exist. It is a small system: one backend process and one PostgreSQL database.

The recommended option is **full ownership with open attachment points**: the backend exposes a REST API, an MCP server and signed webhooks, so an external agent, n8n or a task interface can be attached later without redesign.

The smallest useful release needs no AI: data model, commitments, ledger, follow-up engine, notifications and a Telegram bot.

## Limits of this research

- **Not run:** seventeen of the twenty projects, and every Docker deployment. Memory figures exist only for Vikunja (about 111 MB) and tududi (about 150 MB).
- **WhatsApp:** Meta's own documentation was unreachable from the research environment. The WhatsApp findings come from secondary sources and need confirming.
- **Not retrieved:** contributor counts, issue response times and code coverage.
- **Kindred:** identified as `pike00/Kindred` at about 85% confidence; a second project with the same name was not analysed.
- **The recommended design is unproven.** Its scenario coverage is a design claim until the Phase 0 spikes and the acceptance tests in the roadmap are done.

## Decisions needed before Phase 1

**Superseded by Phase 0** (`11-phase0-results.md`): Python, several users, a separate ticker process, and the open decisions are now in `HANDOFF.md`. The limits above and the list below describe the research stage.

1. Python or Go. The recommendation is Python, mainly for Spanish date parsing and AI libraries; Go would use less memory.
2. One user per installation, or several.
3. Whether messaging third parties over WhatsApp is in scope, or replaced by reminding the owner with a pre-filled link.
