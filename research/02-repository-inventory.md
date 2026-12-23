# Deliverable 2 — Repository inventory and maturity assessment

Data retrieved 2026-12-22.

## How the numbers were obtained

- **Stars, forks, open issues, open pull requests, licence, archived flag:** GitHub search API and repository pages. Raw data: `data/github-stats.tsv`.
- **Commits, authors, tags:** computed from full-history clones. Raw data: `data/git-stats.tsv`.
- **Contributors:** GitHub's contributor count could not be retrieved for any repository. The "authors" column is the number of distinct commit-author email addresses in the clone, which over-counts people who use several addresses.
- **Unknown for every repository:** issue response times, code coverage, Dependabot alert activity. Only the presence of a Dependabot or Renovate configuration file was checked.
- **How each project was examined** is stated in the last column. "Run" means the application was started here and exercised through its API. "Read" means source code only. No project was run in Docker, because no Docker daemon was available.

## Inventory

| Project | Language and architecture | Stars | Forks | Authors (all / last 12 m) | Latest release | Last commit | Licence | Docker | API | Examined |
|---|---|---:|---:|---:|---|---|---|---|---|---|
| [OpenJarvis](https://github.com/open-jarvis/OpenJarvis) | Python + mandatory Rust extension; FastAPI agent framework | 23,257 | 5,789 | 172 / 172 | desktop-v1.0.5, 2026-11-11 | 2026-12-22 | Apache-2.0 | Yes; compose has no data volume | OpenAI-compatible plus private REST; one shared key | Read; scheduler run |
| [OpenUltron](https://github.com/codeWithNitish01/OpenUltron) | Renamed copy of OpenJarvis plus Windows desktop layer | 2,780 | 433 | 18 / 18 | ultron-v1.1.0, 2026-12-13 | 2026-12-22 | Apache-2.0 | Inherited | Inherited | Read |
| [Nod](https://github.com/n8n-io/nod) | TypeScript; Fastify, PostgreSQL, pg-boss, sandbox containers | 7,896 | 1,180 | 70 / 70 | nod-v0.11.2, 2026-12-21 | 2026-12-22 | Apache-2.0 | Yes | About 129 private routes; no OpenAPI | Read |
| [n8n](https://github.com/n8n-io/n8n) | TypeScript; workflow engine, SQLite or PostgreSQL, optional Redis | 214,917 | 61,925 | 955 / 460 | n8n@3.6.8, 18 Dec (year not shown) | 2026-12-22 | Sustainable Use License; enterprise parts separate | Yes | Public REST with OpenAPI | Read |
| [Vikunja](https://github.com/go-vikunja/vikunja) | Go single binary; SQLite, PostgreSQL or MySQL | 6,428 | 943 | 221 / 98 | v2.9.1, 2026-12-18 | 2026-12-22 | AGPL-3.0-or-later | Yes | REST v1 and v2, OpenAPI, scoped tokens, webhooks | **Run** |
| [Super Productivity](https://github.com/super-productivity/super-productivity) | TypeScript; Angular client, IndexedDB, optional sync server | 24,841 | 2,490 | 640 / 314 | v20.4.0, 2026-12-18 | 2026-12-22 | MIT | Static web image only | None server-side | Read |
| [Donetick](https://github.com/donetick/donetick) | Go; SQLite or PostgreSQL | 2,840 | 245 | 60 / 44 | v0.1.91, 2 Dec (year not shown) | 2026-12-21 | AGPL-3.0 | Yes | REST; 56 of 155 routes documented | **Run** |
| [tududi](https://github.com/chrisvel/tududi) | Node; Express, Sequelize, PostgreSQL only | 3,619 | 325 | 63 / 50 | v2.1.8, 2026-12-20 | 2026-12-22 | MIT | Yes | REST `/api/v1`, API tokens, webhooks, MCP | **Run** |
| [Monica](https://github.com/monicahq/monica) | PHP; Laravel; three unrelated code lines | 26,127 | 2,672 | 21 / 21 (6.0 line only) | v4.1.2, 2024-05-04 (stable) | 2026-12-21 | AGPL-3.0-or-later | Yes | 4.x full; 5.x minimal; 6.0 preview broad, with MCP | Read |
| [Kindred](https://github.com/pike00/Kindred) (identified at about 85% confidence) | Python; FastAPI, PostgreSQL, Redis, Meilisearch | unknown | unknown | 1 human plus AI-authored commits | pre-1.0 | 2026 | Elastic License 2.0 (not open source) | Yes | REST, 196 routes | Read |
| [Memos](https://github.com/usememos/memos) | Go single binary; SQLite, PostgreSQL or MySQL | 65,237 | 5,093 | 496 / 162 | 26.11.3, 28 Nov (year not shown) | 2026-12-22 | MIT | Yes | REST and RPC, OpenAPI, tokens, MCP | Read |
| [AFFiNE](https://github.com/toeverything/AFFiNE) | TypeScript; NestJS server, PostgreSQL, Redis | 83,179 | 6,032 | 348 / 119 | v0.27.4, 18 Aug (year not shown) | 2026-12-20 | MIT for clients; server under a non-open enterprise licence | Yes | No documented public API | Read |
| [AppFlowy](https://github.com/AppFlowy-IO/AppFlowy) and [AppFlowy-Cloud](https://github.com/AppFlowy-IO/AppFlowy-Cloud) | Flutter and Rust client; Rust server | 80,762 / 2,033 | 6,532 / 613 | 400 / 2 and 42 / 3 | 0.15.3, 2026-12-11; server 0.9.64, 2025-07-04 | 2026-10-28; server 2026-09-11 | AGPL-3.0 legacy source; official images closed | 11 services | Legacy REST, session tokens only | Read |
| [SiYuan](https://github.com/siyuan-note/siyuan) | Go kernel; JSON files plus SQLite index | 47,786 | 3,177 | 154 / 68 | v3.9.0, 10 Dec (year not shown) | 2026-12-10 | AGPL-3.0 | Yes | Documented token API, about 790 routes | Read |
| [Logseq](https://github.com/logseq/logseq) | ClojureScript; SQLite graphs | 46,000 | 2,929 | 414 / 87 | 2.0.4 beta, 4 Dec (year not shown) | 2026-12-21 | AGPL-3.0 | Static web image only | CLI; sync server tied to AWS Cognito | Read |
| [Khoj](https://github.com/khoj-ai/khoj) | Python; FastAPI, Django ORM, PostgreSQL with pgvector | 38,516 | 2,609 | 103 / 41 | 2.0.0, 2026-12-20 | 2026-12-19 | AGPL-3.0 | Yes | REST with API keys | Read |
| [Letta](https://github.com/letta-ai/letta) | Python; source removed from main branch | 25,799 | 2,707 | 164 / 18 | 0.16.8, 2026-05-14 | 2026-10-18 | Apache-2.0 | Archive only | REST (archive branch) | Read |
| [Personal Management System](https://github.com/Volmarg/personal-management-system) | PHP; Symfony 7, MariaDB, separate Vue front end | 4,215 | 348 | 12 / 2 | v3.0.0, 2026-11-30 | 2026-12-21 | MIT | 5 containers | JSON API with JWT; no OpenAPI | Read |
| [Dotstell](https://github.com/dotstell/dotstell) | TypeScript; Next.js, Supabase | 12 | 2 | 3 / 3 (one person) | v0.9.2, 2026-10-19 | 2026-12-01 | AGPL-3.0 | None | Session-bound; read-only MCP | Read |
| [offPIM](https://github.com/lybekk/offPIM) | Vue 2, PouchDB; client only | 79 | 8 | 4 / 1 | v0.5.0, 2020-08-23 | 2026-07-30 | MIT | None | None | Read |

## Activity

| Project | Commits, last 6 m | Commits, last 12 m | Authors with 10+ commits, last 12 m | Tags, last 12 m | Open issues | Open PRs | Published security advisories | Dependency bot config |
|---|---:|---:|---:|---:|---:|---:|---|---|
| OpenJarvis | 631 | 1,476 | 17 | 438 | 72 | 85 | 0 | Dependabot |
| OpenUltron | 121 | 121 | 4 | 3 | 15 | 23 | 0 | none |
| Nod | 2,258 | 2,258 | 19 | 93 | 160 | 318 | 0 | Dependabot |
| n8n | 9,235 | 13,219 | 110 | 521 | 327 | 818 | about 251–260 | none found |
| Vikunja | 3,180 | 4,955 | 10 | 17 | 191 | 82 | 157 | Renovate |
| Super Productivity | 2,391 | 6,394 | 27 | 122 | 1,025 | 335 | 2 | Dependabot |
| Donetick | 241 | 395 | 3 | 107 | 224 | 35 | 1 | none found |
| tududi | 705 | 968 | 4 | 151 | 9 | 8 | 11–20 | none found |
| Monica (6.0 line) | 787 | 787 | 3 | 3 | 382 | 14 | 0 | none found |
| Memos | 590 | 1,097 | 9 | 25 | 29 | 57 | 1 | none found |
| AFFiNE | 354 | 813 | 5 | 161 | 617 | 60 | 2 | Renovate |
| AppFlowy / Cloud | 2 / 5 | 3 / 15 | 0 / 0 | 30 / 0 | 716 / 98 | 99 / 16 | 0 / 0 | none found |
| SiYuan | 9,091 | 12,034 | 7 | 292 | 6 | 0 | 374 | Dependabot |
| Logseq | 1,350 | 3,842 | 9 | 7 | 777 | 136 | 1 | none found |
| Khoj | 99 | 149 | 1 | 7 | 4 | 0 | 6 | none found |
| Letta | 12 | 744 | 11 | 6 | 0 | 0 | 0 | none found |
| PMS | 76 | 135 | 1 | 5 | 2 | 1 | 0 | none found |
| Dotstell | 714 | 714 | 3 | 18 | 5 | 1 | 0 | none found |
| offPIM | 4 | 4 | 0 | 0 | 0 | 0 | 0 | none found |

A high advisory count is not a negative signal in itself. It shows that vulnerabilities are being reported and published; a count of zero on a young project mostly shows that nobody has looked.

## Maturity classification

| Class | Projects | Basis |
|---|---|---|
| **Established** | n8n, Vikunja, Super Productivity, Memos, SiYuan, Logseq, AFFiNE | Five or more years or a large contributor base, regular releases, continuous integration, several active committers |
| **Fast-growing, young** | OpenJarvis, Nod, tududi, Donetick | Under three years old or under one year of history; high commit rates; pre-1.0 or self-declared alpha or beta |
| **In transition** | Monica | Stable line untouched since 2024; current work is a preview rewrite with no shared history |
| **Personal projects** | PMS, Kindred, Dotstell, OpenUltron | One effective maintainer; PMS has no tests or CI |
| **Declining, retired or closed** | Khoj (README declares maintenance mode), Letta (source removed from main, archive unsupported), AppFlowy (server archived, official builds closed), offPIM (author states inactive) | Statements in the repositories themselves |

No project fits "research project" cleanly; OpenJarvis is closest, with evaluation and benchmarking code alongside the assistant.

## Maturity score

Each project gets 0 to 5, as the sum of five criteria. The weights reflect what matters when depending on a project for years, and none of them is stars.

| Criterion | Points | Reasoning |
|---|---:|---|
| A maintained, stable release line exists | 1.5 | The largest single risk is depending on a preview or a retired line |
| Three or more authors with 10+ commits in the last 12 months | 1.0 | Survives one person leaving |
| At least three years of history | 1.0 | Has been through upgrades and breaking changes |
| Automated tests run in CI | 1.0 | Regressions are caught |
| Regular tagged releases in the last 12 months | 0.5 | Predictable upgrades |

| Project | Stable line | Team | Age | Tests in CI | Releases | Score (rounded) |
|---|---:|---:|---:|---:|---:|---:|
| n8n | 1.5 | 1 | 1 | 1 | 0.5 | 5 |
| Super Productivity | 1.5 | 1 | 1 | 1 | 0.5 | 5 |
| Memos | 1.5 | 1 | 1 | 1 | 0.5 | 5 |
| Vikunja | 1.5 | 1 | 1 | 1 | 0.5 | 4 (some features need a licence key) |
| SiYuan | 1.5 | 1 | 1 | 0 (not confirmed) | 0.5 | 4 |
| Logseq | 1 (2.0 is beta) | 1 | 1 | 1 | 0 | 4 |
| AFFiNE | 1 | 1 | 1 | 1 | 0.5 | 4 |
| OpenJarvis | 0 (alpha) | 1 | 0 | 1 | 0.5 | 3 |
| Donetick | 0.5 | 1 | 0 | 0.5 | 0.5 | 3 |
| tududi | 1 | 0.5 | 1 | 0.5 | 0.5 | 3 |
| Nod | 0 | 1 | 0 | 1 | 0.5 | 2 |
| Monica | 0 | 1 | 0 (6.0 line) | 1 | 0 | 2 |
| Khoj | 0.5 | 0 | 1 | 0.5 | 0 | 2 |
| AppFlowy | 0 | 0 | 1 | 1 | 0 | 2 |
| PMS | 1 | 0 | 1 | 0 | 0 | 2 |
| Letta | 0 | 0 | 1 | 0 | 0 | 1 |
| Kindred | 0 | 0 | 0 | 0.5 | 0 | 1 |
| Dotstell | 0 | 0 | 0 | 0 | 0.5 | 1 |
| OpenUltron | 0 | 0.5 | 0 | 0 | 0 | 1 |
| offPIM | 0 | 0 | 1 | 0 | 0 | 0 (abandoned; set to 0) |

Where a criterion could not be confirmed from the code, it was scored 0 or 0.5 and not assumed.

## Leads outside the brief's list

These came up in topic searches. None was inspected; descriptions are the repositories' own.

| Project | Licence | Why it may matter |
|---|---|---|
| [Casvt/MIND](https://github.com/Casvt/MIND) | GPL-3.0 | Self-hosted reminders with push notifications |
| [JinyangWang27/people-context](https://github.com/JinyangWang27/people-context) | MIT | Local memory about people, exposed as an MCP server |
| [mem0ai/mem0](https://github.com/mem0ai/mem0), [topoteretes/cognee](https://github.com/topoteretes/cognee) | Apache-2.0 | Agent-memory layers; alternatives to Letta for conversational context only |
| [mayswind/ezbookkeeping](https://github.com/mayswind/ezbookkeeping) | MIT | Personal finance; possible ledger reference |
| [sneg55/pingcrm](https://github.com/sneg55/pingcrm), [arvarik/contrack](https://github.com/arvarik/contrack) | AGPL-3.0 | Personal CRMs |
| [theexperiencecompany/gaia](https://github.com/theexperiencecompany/gaia) | unclear | Proactive assistant with follow-ups |

No established open-source project dedicated to personal debt follow-up was found.
