# Project discovery: personal memory, obligations and assistant platform

Research completed 2026-12-22. This directory holds the investigation and the Phase 0 results; no product code has been written. Throwaway spike code is in `../spikes/`.

**Result:** no existing project covers the requirement or is worth forking. The recommendation is an owned backend on PostgreSQL with open attachment points. Start with `01-executive-summary.md`.

## Deliverables

| # | File | Contents |
|---|---|---|
| 1 | [01-executive-summary.md](01-executive-summary.md) | Conclusion, findings, limits, decisions needed |
| 2 | [02-repository-inventory.md](02-repository-inventory.md) | Statistics, activity, maturity classes and scores |
| 3 | [03-feature-comparison.md](03-feature-comparison.md) | Capability by capability, with verified versus code-read status |
| 4 | [04-architecture-analysis.md](04-architecture-analysis.md) | Architecture of each serious candidate and patterns adopted |
| 5 | [05-domain-model.md](05-domain-model.md) | Entities, ledger, state machines, follow-up policy, example schema |
| 6 | [06-acceptance-matrix.md](06-acceptance-matrix.md) | Scenarios A to L against projects and architectures |
| 7 | [07-architecture-alternatives.md](07-architecture-alternatives.md) | Extend, compose, build, hybrid |
| 8 | [08-recommendation.md](08-recommendation.md) | Weighted scores, the seventeen questions, Options A, B and C, the winner |
| 9 | [09-roadmap.md](09-roadmap.md) | Phases 0 to 10 |
| 10 | [10-adrs.md](10-adrs.md) | Fourteen architecture decision records |
| 11 | [11-phase0-results.md](11-phase0-results.md) | Phase 0 spikes, measured numbers, language choice |

## Research notebook

Per-repository findings with file paths, line numbers, diagrams, capability tables, scores and open questions.

| File | Repositories or topics |
|---|---|
| [notebook/01-openjarvis-openultron.md](notebook/01-openjarvis-openultron.md) | OpenJarvis, OpenUltron |
| [notebook/02-nod-n8n.md](notebook/02-nod-n8n.md) | Nod, n8n |
| [notebook/03-vikunja-donetick.md](notebook/03-vikunja-donetick.md) | Vikunja, Donetick (both run) |
| [notebook/04-superproductivity-tududi.md](notebook/04-superproductivity-tududi.md) | Super Productivity, tududi (tududi run) |
| [notebook/05-monica-kindred.md](notebook/05-monica-kindred.md) | Monica, Kindred |
| [notebook/06-memos-khoj-letta.md](notebook/06-memos-khoj-letta.md) | Memos, Khoj, Letta |
| [notebook/07-knowledge-apps.md](notebook/07-knowledge-apps.md) | AFFiNE, AppFlowy, SiYuan, Logseq |
| [notebook/08-pms-dotstell-offpim.md](notebook/08-pms-dotstell-offpim.md) | Personal Management System, Dotstell, offPIM |
| [notebook/09-stats-whatsapp-building-blocks.md](notebook/09-stats-whatsapp-building-blocks.md) | GitHub statistics, WhatsApp and Telegram, schedulers, ledgers, search |
| [notebook/10-channel-terms.md](notebook/10-channel-terms.md) | WhatsApp and Telegram terms, from their own pages |
| [notebook/11-ai-layer.md](notebook/11-ai-layer.md) | Tool calling run, AI layer comparison |

## Data

| File | Contents |
|---|---|
| [data/git-stats.tsv](data/git-stats.tsv) | Commits, authors, tags, CI and Docker files, computed from full-history clones |
| [data/github-stats.tsv](data/github-stats.tsv) | Stars, forks, issues, pull requests, licence, releases, advisories |

## Method and limits

- All twenty repositories were cloned with full history and examined in source code. Upstream repositories were not modified.
- Vikunja, Donetick and tududi were run as plain processes and exercised through their APIs. The OpenJarvis task scheduler was run in isolation.
- No Docker daemon was available, so no Docker deployment was tested and the other projects were not run.
- The GitHub API was only partly reachable; contributor counts and some release years are unknown.
- Meta's WhatsApp documentation was unreachable during the research; Phase 0 read it (notebook 10), and it replaces the secondary sources.
- Every capability is labelled as verified by running, read in code, partial, custom or unsupported.

## Rejected alternatives

| Alternative | Reason |
|---|---|
| Fork tududi | The reusable parts are the easy ones; fast-moving single-maintainer upstream |
| Fork Personal Management System | Flat money model with floats; no tests or CI |
| Compose agent + Vikunja + Monica | No home for the ledger; three sources of truth; fails four scenarios |
| Monica as the people service | No maintained stable line; no outbound webhooks |
| n8n as the follow-up scheduler | Business rules outside the backend; per-item state still ours |
| OpenJarvis, Nod or Khoj scheduling or memory | Every run needs a language model; memory capped or unstructured |
| Letta | Retired |
| AFFiNE, AppFlowy | Server not open source |
| Unofficial WhatsApp libraries | Breach of WhatsApp's terms |
